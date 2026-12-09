"""Night Shift dynamic run_workflow orchestrator for 8-10 hour autonomous runs."""

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

ws = Path(args.get("workspace") or WORKSPACES[0]).resolve()
plugin_root = Path(
    args.get("plugin_root") or Path.home() / ".gemini" / "config" / "plugins" / "night-shift"
).resolve()
scripts_dir = plugin_root / "scripts"
if str(scripts_dir) not in sys.path:
    sys.path.insert(0, str(scripts_dir))

import daemon_ctl  # noqa: E402
import night_shift_state  # noqa: E402

PLAN_PATH = ws / "docs" / "NIGHT_SHIFT_PLAN.md"
BUILD_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["ready_for_review", "blocked_on_decision"]},
        "summary": {"type": "string"},
        "tests_passed": {"type": "integer"},
        "all_tests_passed": {"type": "boolean"},
        "decision_question": {"type": "string"},
        "localhost_url": {"type": "string"},
    },
    "required": ["status", "summary", "tests_passed", "all_tests_passed"],
}
CHECKER_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["PASS", "FAIL"]},
        "findings": {"type": "string"},
    },
    "required": ["status", "findings"],
}
CRITIC_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["PASS", "FAIL", "BLOCKED_ON_DECISION"]},
        "required_fixes": {"type": "string"},
        "decision_question": {"type": "string"},
        "summary": {"type": "string"},
    },
    "required": ["status", "summary"],
}


def _bump_calls(state: dict, n: int = 1) -> None:
    state["agent_calls_used"] = int(state.get("agent_calls_used", 0) or 0) + n
    night_shift_state.save_state(ws, state)


def _commit_green_piece(piece_id: str, title: str) -> str:
    subprocess.run(["git", "add", "-A"], cwd=str(ws), check=False)
    subprocess.run(
        ["git", "commit", "-m", f"night-shift({piece_id}): {title}"],
        cwd=str(ws),
        check=False,
    )
    proc = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=str(ws),
        capture_output=True,
        text=True,
        check=False,
    )
    return (proc.stdout or "").strip()


def _extract_piece_plan(full_plan: str, piece_id: str) -> str:
    """Return only the relevant piece section from NIGHT_SHIFT_PLAN.md to save tokens."""
    if not full_plan:
        return ""
    lines = full_plan.splitlines()
    captured = []
    in_section = False
    for line in lines:
        if line.startswith("#") and piece_id in line:
            in_section = True
        elif in_section and line.startswith("## ") and piece_id not in line:
            break
        if in_section:
            captured.append(line)
    return "\n".join(captured)[:2500] if captured else full_plan[:2500]


def _diff_fingerprint() -> str:
    proc = subprocess.run(
        ["git", "diff", "HEAD"],
        cwd=str(ws),
        capture_output=True,
        text=True,
        check=False,
    )
    return hashlib.sha256((proc.stdout or "").encode("utf-8", errors="ignore")).hexdigest()[:16]


plan_text = PLAN_PATH.read_text(encoding="utf-8") if PLAN_PATH.exists() else ""
wrap_reason = "all_ready_pieces_processed"

phase("Night Shift Loop")
while True:
    state = night_shift_state.load_state(ws)
    dl = night_shift_state.check_deadline(state)
    if dl["should_stop"]:
        wrap_reason = dl["reason"]
        log(f"Stopping loop: {wrap_reason}")
        break

    live_quota = night_shift_state.evaluate_live_quota(night_shift_state.fetch_agy_usage(), state)
    if live_quota["action"] == "wrap_up":
        wrap_reason = live_quota["reason"]
        log(f"Stopping loop on live quota: {wrap_reason}")
        break
    elif live_quota["action"] == "pause_until_reset":
        daemon_ctl.stop_daemons(ws)
        reset_iso = live_quota["reset_time_iso"]
        night_shift_state.append_audit(ws, "paused_for_5h_quota_reset", details={"reset_time_iso": reset_iso})
        log(f"5-hour quota at >=90% used; pausing until {reset_iso} before resuming...")
        from datetime import datetime, timezone
        reset_dt = datetime.fromisoformat(reset_iso.replace("Z", "+00:00"))
        sleep_s = max(10, int((reset_dt - datetime.now(timezone.utc)).total_seconds()) + 15)
        time.sleep(sleep_s)
        night_shift_state.append_audit(ws, "resumed_after_5h_quota_reset")
        continue

    piece = night_shift_state.next_ready_piece(state)
    if not piece:
        has_pending = any(p.get("status") == "pending" for p in state.get("pieces", []))
        if has_pending:
            wrap_reason = "deadlocked_dependencies"
            log("Stopping loop: pending pieces exist but none are ready (dependency deadlock).")
        else:
            log("No more ready pieces (all completed or blocked on decisions).")
        break

    pid = piece["id"]
    night_shift_state.validate_scope(state, pid)
    piece_start = time.monotonic()
    max_piece_min = int(state.get("max_piece_minutes", 45))
    max_rounds = int(state.get("max_review_rounds", 4))

    phase(f"Piece {pid}: {piece['title']}")
    piece["status"] = "in_progress"
    night_shift_state.save_state(ws, state)
    night_shift_state.append_audit(ws, "piece_started", pid)

    feedback = ""
    passed = False
    blocked_decision = None
    prev_diff_fp = None
    prev_blocker_fp = None
    piece_plan_slice = _extract_piece_plan(plan_text, pid)

    for round_idx in range(1, max_rounds + 1):
        round_start = time.monotonic()
        state = night_shift_state.load_state(ws)
        dl = night_shift_state.check_deadline(state)
        if dl["should_stop"]:
            wrap_reason = dl["reason"]
            log(f"Deadline/quota hit mid-piece {pid}: {wrap_reason}")
            break

        elapsed_min = (time.monotonic() - piece_start) / 60.0
        if elapsed_min > max_piece_min:
            log(f"Circuit breaker: {pid} exceeded {max_piece_min}m")
            break

        builder_prompt = (
            f"You are building Night Shift piece `{pid}`: {piece['title']}.\n"
            f"Target workspace directory (ALL reads/writes/commands MUST target this path): `{ws}`\n"
            f"Piece spec:\n{piece_plan_slice}\n\n"
            "Rules:\n"
            f"- Use `python3 {scripts_dir / 'repo_search.py'} <terms>` before reading files; hard limit of 6 read/search steps before writing code/tests.\n"
            "- Keep files modular (soft 250 lines, hard 400 lines) and reuse existing helpers.\n"
            "- Work ONLY in the isolated local environment (never touch live DBs, prod, or real emails).\n"
            "- Iterate with targeted quiet tests (preserving failure tracebacks), then run the full suite before review (and re-run the full suite AFTER any production build like `npm run build` when server behavior depends on `dist/`).\n"
            "- If you hit an ambiguous business/pricing/legal decision, do NOT guess: return status='blocked_on_decision' with decision_question.\n"
        )
        if piece.get("decision_resolution"):
            builder_prompt += f"\nUser Decision Resolution (MUST follow): {piece['decision_resolution']}\n"
        if piece.get("wip_patch") or piece.get("wip_branch"):
            wip_info = piece.get("wip_patch") or piece.get("wip_branch")
            builder_prompt += (
                f"\nPrior quarantined WIP exists (`{wip_info}` / branch `{piece.get('wip_branch')}`). "
                "Inspect it for reusable partial work, but keep only clean, tested changes.\n"
            )
        if feedback:
            builder_prompt += f"\nFix these findings from round {round_idx - 1}:\n{feedback}\n"

        build_res = await agent(builder_prompt, schema=BUILD_SCHEMA, role=f"Build {pid}", model="inherit")
        _bump_calls(state, 1)

        if build_res["status"] == "blocked_on_decision":
            blocked_decision = build_res.get("decision_question") or "Business decision required."
            break

        if not build_res.get("all_tests_passed", True):
            feedback = f"Full unit test suite failed. Fix failing tests before breaker/critic review.\nBuilder summary: {build_res['summary']}"
            continue

        # Start piece dev server if configured and not already running
        localhost_url = piece.get("health_url") or build_res.get("localhost_url") or "none"
        if piece.get("dev_server_cmd"):
            try:
                daemon_ctl.start_daemon(
                    ws,
                    f"piece-{pid}",
                    piece["dev_server_cmd"],
                    port=piece.get("port"),
                    health_url=piece.get("health_url"),
                )
            except Exception as exc:
                log(f"Dev server startup failed for {pid}: {exc}")

        # Run 3 adversarial AI checkers in parallel on Low tier (flash)
        checker_specs = [
            ("night-shift-breaker-edge", f"Edge/Race Checker ({pid})"),
            ("night-shift-breaker-security", f"Security/Isolation Checker ({pid})"),
            ("night-shift-breaker-ux", f"UX/Live-App Checker ({pid})"),
        ]

        def _checker_prompt(spec: tuple[str, str]) -> str:
            if spec[0] == "night-shift-breaker-ux":
                return (
                    f"Test piece `{pid}` ({piece['title']}) as a real user in workspace `{ws}`.\n"
                    "Do NOT determine bugs from static code alone: actually USE the running app on "
                    f"`{localhost_url}` (via headless browser / Playwright or live HTTP/CLI calls) to exercise "
                    "the feature's use cases and acceptance criteria, then report back runtime findings.\n"
                    f"Piece spec:\n{piece_plan_slice}\n"
                    f"Builder summary: {build_res['summary']}.\n"
                    "Report only severity-gated runtime/contract failures."
                )
            return (
                f"Adversarially test and try to break piece `{pid}` ({piece['title']}) in workspace `{ws}`. "
                "The full unit test suite already passed, so prior pieces are regression-verified. "
                "Inspect ONLY the current piece's `git diff` and new files. "
                f"Builder summary: {build_res['summary']}. "
                f"Localhost URL (if any): {localhost_url}. "
                "Report only severity-gated failures."
            )

        checker_reports = await parallel(
            checker_specs,
            lambda spec: agent(
                _checker_prompt(spec),
                schema=CHECKER_SCHEMA,
                type_name=spec[0],
                role=spec[1],
                model="flash",
            ),
        )
        _bump_calls(state, 3)

        critic_res = await agent(
            f"Review piece `{pid}` ({piece['title']}) — Round {round_idx}/{max_rounds} in `{ws}`.\n"
            "Before returning PASS, run the project's full test suite directly via run_command on the current worktree (including any built artifacts like `dist/`) and verify 0 failures.\n"
            f"Builder: {json.dumps(build_res)}\n"
            f"Checkers: {json.dumps(checker_reports)}\n",
            schema=CRITIC_SCHEMA,
            type_name="night-shift-critic",
            role=f"Critic {pid} R{round_idx}",
            model="inherit",
        )
        _bump_calls(state, 1)

        failed_checkers = [
            spec[0] for spec, rep in zip(checker_specs, checker_reports) if rep.get("status") == "FAIL"
        ]
        failure_summary = ""
        if critic_res["status"] != "PASS":
            raw_fix = critic_res.get("required_fixes") or critic_res.get("decision_question") or critic_res.get("summary") or ""
            failure_summary = " ".join(raw_fix.split())[:180]
        night_shift_state.append_audit(
            ws,
            "critic_round",
            pid,
            {
                "round": round_idx,
                "status": critic_res["status"],
                "round_duration_s": round(time.monotonic() - round_start, 1),
                "failed_checkers": failed_checkers,
                "failure_summary": failure_summary,
            },
        )

        if critic_res["status"] == "PASS":
            cur_piece = next(p for p in state["pieces"] if p["id"] == pid)
            cur_piece["tests_passed"] = int(build_res.get("tests_passed", 0))
            cur_piece["review_rounds"] = round_idx
            passed = True
            break
        elif critic_res["status"] == "BLOCKED_ON_DECISION":
            blocked_decision = critic_res.get("decision_question") or critic_res["summary"]
            break
        else:
            cur_diff_fp = _diff_fingerprint()
            cur_blocker_fp = hashlib.sha256(
                (critic_res.get("required_fixes") or critic_res["summary"]).encode("utf-8", errors="ignore")
            ).hexdigest()[:16]
            if cur_diff_fp == prev_diff_fp and cur_blocker_fp == prev_blocker_fp:
                log(f"No-progress circuit breaker triggered on {pid} at round {round_idx}.")
                break
            prev_diff_fp = cur_diff_fp
            prev_blocker_fp = cur_blocker_fp
            feedback = f"Critic: {critic_res.get('required_fixes', critic_res['summary'])}\nCheckers: {json.dumps(checker_reports)}"

    daemon_ctl.stop_daemons(ws)

    if passed:
        sha = _commit_green_piece(pid, piece["title"])
        cur_piece = next(p for p in state["pieces"] if p["id"] == pid)
        cur_piece["status"] = "completed"
        cur_piece["commit_sha"] = sha
        night_shift_state.save_state(ws, state)
        night_shift_state.append_audit(
            ws,
            "piece_completed",
            pid,
            {
                "commit_sha": sha,
                "duration_s": round(time.monotonic() - piece_start, 1),
                "rounds": cur_piece.get("review_rounds", 1),
                "tests_passed": cur_piece.get("tests_passed", 0),
            },
        )
        log(f"Piece {pid} PASSED and committed ({sha}).")
    elif blocked_decision:
        wip = night_shift_state.quarantine_dirty_worktree(ws, pid)
        deps = night_shift_state.block_piece_and_dependents(
            state, pid, status="blocked_on_decision", question=blocked_decision, wip_branch=wip
        )
        night_shift_state.save_state(ws, state)
        night_shift_state.append_audit(
            ws, "piece_blocked_on_decision", pid, {"blocked_dependents": deps, "wip_branch": wip}
        )
        log(f"Piece {pid} blocked on decision; paused dependents {deps}. Continuing independent work.")
    elif wrap_reason in ("deadline_reached", "quota_90_percent"):
        # Stopped mid-piece due to deadline/quota; break to wrap_up
        break
    else:
        wip = night_shift_state.quarantine_dirty_worktree(ws, pid)
        deps = night_shift_state.block_piece_and_dependents(
            state, pid, status="needs_human_review", question="Exceeded max review rounds or time budget.", wip_branch=wip
        )
        night_shift_state.save_state(ws, state)
        night_shift_state.append_audit(
            ws, "piece_circuit_breaker", pid, {"blocked_dependents": deps, "wip_branch": wip}
        )
        log(f"Piece {pid} hit circuit breaker; quarantined to {wip} and continuing independent work.")

phase("Graceful Wrap-Up")
active_id = next((p["id"] for p in night_shift_state.load_state(ws)["pieces"] if p["status"] == "in_progress"), None)
wrap_result = night_shift_state.wrap_up(ws, wrap_reason, active_piece_id=active_id)
log(f"Wrap-up complete: {json.dumps(wrap_result)}")
