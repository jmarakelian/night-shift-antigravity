#!/usr/bin/env python3
"""Deterministic state, DAG scheduler, timezone deadline math, and wrap-up/report generator."""

import argparse
import json
import re
import subprocess
import sys
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import daemon_ctl  # noqa: E402
import preflight  # noqa: E402


STATE_REL = Path(".night-shift/state.json")
AUDIT_REL = Path(".night-shift/audit.jsonl")
PROGRESS_REL = Path(".night-shift/progress.log")


def state_path(workspace: Path) -> Path:
    return workspace / STATE_REL


def load_state(workspace: Path) -> Dict[str, Any]:
    path = state_path(workspace)
    if not path.exists():
        raise FileNotFoundError(f"No Night Shift state found at {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(workspace: Path, state: Dict[str, Any]) -> None:
    path = state_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def append_audit(
    workspace: Path,
    event: str,
    piece_id: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    record = {
        "ts": ts,
        "event": event,
        "piece_id": piece_id,
        "details": details or {},
    }
    audit_file = workspace / AUDIT_REL
    audit_file.parent.mkdir(parents=True, exist_ok=True)
    with open(audit_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")

    progress_file = workspace / PROGRESS_REL
    summary = f"[{ts}] {event}"
    if piece_id:
        summary += f" ({piece_id})"
    if details:
        compact = ", ".join(f"{k}={v}" for k, v in details.items())
        summary += f": {compact}"
    with open(progress_file, "a", encoding="utf-8") as f:
        f.write(summary + "\n")


def parse_stop_time(
    stop_time_str: str,
    tz_name: str,
    now: Optional[datetime] = None,
) -> datetime:
    """Parse HH:MM, H:MM AM/PM, or ISO datetime into a timezone-aware datetime.

    For time-of-day inputs without a date, rolls to tomorrow if that time has
    already passed today in `tz_name` (standard overnight shift behavior).
    """
    tz = ZoneInfo(tz_name)
    ref = now.astimezone(tz) if now else datetime.now(tz)
    raw = stop_time_str.strip()

    # Try full ISO-8601 first
    if "T" in raw or re.match(r"^\d{4}-\d{2}-\d{2}", raw):
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return dt.astimezone(tz)

    # Try 12-hour AM/PM
    m12 = re.match(r"^(\d{1,2}):(\d{2})\s*([AaPp][Mm])$", raw)
    if m12:
        hour = int(m12.group(1))
        minute = int(m12.group(2))
        ampm = m12.group(3).upper()
        if hour < 1 or hour > 12 or minute > 59:
            raise ValueError(f"Invalid 12-hour time: {stop_time_str}")
        if ampm == "AM":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
    else:
        m24 = re.match(r"^(\d{1,2}):(\d{2})$", raw)
        if not m24:
            raise ValueError(
                f"Unsupported stop_time format '{stop_time_str}'. Use 'HH:MM', 'H:MM AM/PM', or ISO-8601."
            )
        hour = int(m24.group(1))
        minute = int(m24.group(2))
        if hour > 23 or minute > 59:
            raise ValueError(f"Invalid 24-hour time: {stop_time_str}")

    candidate = ref.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= ref:
        candidate += timedelta(days=1)
    return candidate


def fetch_agy_usage(timeout_s: float = 10.0) -> Optional[Dict[str, Any]]:
    """Query `agy usage --json` for live 5-hour and weekly quota remaining_fraction."""
    try:
        proc = subprocess.run(
            ["agy", "usage", "--json"],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        data = json.loads(proc.stdout)
        if data.get("status") != "SUCCESS":
            return None
        return data
    except Exception:
        return None


def evaluate_live_quota(
    usage_data: Optional[Dict[str, Any]],
    state: Dict[str, Any],
    now: Optional[datetime] = None,
    min_remaining_fraction: float = 0.10,
) -> Dict[str, Any]:
    """Evaluate live `agy usage --json` buckets against 90% usage (<=10% remaining).

    Returns:
      - {"action": "continue"}
      - {"action": "pause_until_reset", "reason": "five_hour_quota_90_percent", "reset_time_iso": ...}
      - {"action": "wrap_up", "reason": "weekly_quota_90_percent" | "five_hour_quota_90_percent"}
    """
    if not usage_data:
        return {"action": "continue", "source": "unavailable"}

    groups = ((usage_data.get("command") or {}).get("data") or {}).get("groups") or []
    buckets: List[Dict[str, Any]] = []
    for g in groups:
        buckets.extend(g.get("buckets") or [])

    weekly = next((b for b in buckets if b.get("window") == "weekly"), None)
    five_h = next((b for b in buckets if b.get("window") == "5h"), None)

    if weekly is not None and float(weekly.get("remaining_fraction", 1.0)) <= min_remaining_fraction:
        return {
            "action": "wrap_up",
            "reason": "weekly_quota_90_percent",
            "remaining_fraction": weekly.get("remaining_fraction"),
            "reset_time_iso": weekly.get("reset_time"),
        }

    max_spend = state.get("max_weekly_spend_fraction")
    start_weekly = state.get("starting_weekly_fraction")
    if weekly is not None and max_spend is not None and start_weekly is not None:
        spent = max(0.0, float(start_weekly) - float(weekly.get("remaining_fraction", 1.0)))
        if spent >= float(max_spend):
            return {
                "action": "wrap_up",
                "reason": "relative_weekly_budget_reached",
                "spent_fraction": spent,
                "budget_fraction": float(max_spend),
                "remaining_fraction": weekly.get("remaining_fraction"),
            }

    if five_h is not None and float(five_h.get("remaining_fraction", 1.0)) <= min_remaining_fraction:
        reset_iso = five_h.get("reset_time")
        if state.get("mode") == "resume_scoped" and reset_iso:
            return {
                "action": "pause_until_reset",
                "reason": "five_hour_quota_90_percent",
                "remaining_fraction": five_h.get("remaining_fraction"),
                "reset_time_iso": reset_iso,
            }

        if reset_iso and state.get("stop_time_iso"):
            tz = ZoneInfo(state.get("timezone", "UTC"))
            reset_dt = datetime.fromisoformat(reset_iso.replace("Z", "+00:00")).astimezone(tz)
            stop_dt = datetime.fromisoformat(state["stop_time_iso"]).astimezone(tz)
            buffer_min = int(state.get("wrap_up_buffer_minutes", 10))
            cutoff_dt = stop_dt - timedelta(minutes=buffer_min)
            if reset_dt < cutoff_dt:
                return {
                    "action": "pause_until_reset",
                    "reason": "five_hour_quota_90_percent",
                    "remaining_fraction": five_h.get("remaining_fraction"),
                    "reset_time_iso": reset_dt.isoformat(),
                }

        return {
            "action": "wrap_up",
            "reason": "five_hour_quota_90_percent",
            "remaining_fraction": five_h.get("remaining_fraction"),
            "reset_time_iso": reset_iso,
        }

    return {"action": "continue", "source": "agy_usage"}


def check_deadline(state: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """Check whether the shift should stop for time deadline or 90% quota guard."""
    max_calls = int(state.get("max_agent_calls", 0) or 0)
    calls_used = int(state.get("agent_calls_used", 0) or 0)
    if max_calls > 0 and calls_used >= int(max_calls * 0.90):
        return {
            "should_stop": True,
            "reason": "quota_90_percent",
            "seconds_remaining": 0,
            "calls_used": calls_used,
            "max_agent_calls": max_calls,
        }

    if state.get("mode") == "resume_scoped" or not state.get("stop_time_iso"):
        return {
            "should_stop": False,
            "reason": None,
            "seconds_remaining": None,
        }

    tz = ZoneInfo(state.get("timezone", "UTC"))
    ref = now.astimezone(tz) if now else datetime.now(tz)
    stop_dt = datetime.fromisoformat(state["stop_time_iso"]).astimezone(tz)
    buffer_min = int(state.get("wrap_up_buffer_minutes", 10))
    cutoff_dt = stop_dt - timedelta(minutes=buffer_min)
    seconds_remaining = int((cutoff_dt - ref).total_seconds())

    if ref >= cutoff_dt:
        return {
            "should_stop": True,
            "reason": "deadline_reached",
            "seconds_remaining": max(0, seconds_remaining),
            "cutoff_iso": cutoff_dt.isoformat(),
            "stop_time_iso": stop_dt.isoformat(),
        }

    return {
        "should_stop": False,
        "reason": None,
        "seconds_remaining": seconds_remaining,
        "cutoff_iso": cutoff_dt.isoformat(),
        "stop_time_iso": stop_dt.isoformat(),
    }


def _piece_map(state: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {p["id"]: p for p in state.get("pieces", [])}


def next_ready_piece(state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return the next pending piece whose dependencies are all completed.

    In `resume_scoped` mode, only pieces inside `locked_scope_ids` are eligible.
    """
    pmap = _piece_map(state)
    scoped = state.get("mode") == "resume_scoped"
    allowed = set(state.get("locked_scope_ids", [])) if scoped else None

    for piece in state.get("pieces", []):
        if scoped and piece["id"] not in allowed:
            continue
        if piece.get("status") != "pending":
            continue
        deps = piece.get("depends_on", [])
        if all(pmap.get(d, {}).get("status") == "completed" for d in deps):
            return piece
    return None


def block_piece_and_dependents(
    state: Dict[str, Any],
    piece_id: str,
    status: str = "blocked_on_decision",
    question: Optional[str] = None,
    wip_branch: Optional[str] = None,
) -> List[str]:
    """Mark `piece_id` blocked and cascade `blocked_by_dependency` to transitive dependents only."""
    pmap = _piece_map(state)
    if piece_id not in pmap:
        raise KeyError(f"Unknown piece_id: {piece_id}")

    target = pmap[piece_id]
    target["status"] = status
    if question:
        target["decision_question"] = question
    if wip_branch:
        target["wip_branch"] = wip_branch

    # Build reverse adjacency list: dep -> [children]
    children: Dict[str, List[str]] = {pid: [] for pid in pmap}
    for p in state.get("pieces", []):
        for dep in p.get("depends_on", []):
            if dep in children:
                children[dep].append(p["id"])

    blocked_dependents: List[str] = []
    q = deque(children.get(piece_id, []))
    visited = set()
    while q:
        cid = q.popleft()
        if cid in visited:
            continue
        visited.add(cid)
        child = pmap[cid]
        if child.get("status") in ("pending", "in_progress"):
            child["status"] = "blocked_by_dependency"
            child["blocked_by"] = piece_id
            blocked_dependents.append(cid)
        for nxt in children.get(cid, []):
            if nxt not in visited:
                q.append(nxt)

    return blocked_dependents


def validate_scope(state: Dict[str, Any], piece_id: str) -> None:
    """Reject out-of-scope pieces when running in `resume_scoped` mode."""
    if state.get("mode") == "resume_scoped":
        allowed = set(state.get("locked_scope_ids", []))
        if piece_id not in allowed:
            raise ValueError(
                f"Scope lock violation: '{piece_id}' is not in locked_scope_ids {sorted(allowed)}"
            )


def _extract_weekly_fraction(usage_data: Optional[Dict[str, Any]]) -> Optional[float]:
    if not usage_data:
        return None
    for g in ((usage_data.get("command") or {}).get("data") or {}).get("groups") or []:
        for b in g.get("buckets") or []:
            if b.get("window") == "weekly" and b.get("remaining_fraction") is not None:
                return float(b["remaining_fraction"])
    return None


def ensure_gitignore(workspace: Path) -> None:
    """Ensure .night-shift/, .venture-studio/, and .DS_Store are ignored by git."""
    gi = workspace / ".gitignore"
    existing = gi.read_text(encoding="utf-8") if gi.exists() else ""
    lines = set(existing.splitlines())
    additions = [entry for entry in (".night-shift/", ".venture-studio/", ".DS_Store") if entry not in lines]
    if additions:
        sep = "\n" if existing and not existing.endswith("\n") else ""
        gi.write_text(existing + sep + "\n".join(additions) + "\n", encoding="utf-8")


def init_session(
    workspace: Path,
    slug: str,
    pieces: List[Dict[str, Any]],
    stop_time_str: Optional[str],
    tz_name: str,
    wrap_up_buffer_minutes: int = 10,
    max_review_rounds: int = 4,
    max_piece_minutes: int = 45,
    max_agent_calls: int = 0,
    max_weekly_spend_fraction: Optional[float] = None,
    starting_weekly_fraction: Optional[float] = None,
    base_branch: str = "main",
    branch_name: Optional[str] = None,
) -> Dict[str, Any]:
    dag_errors = preflight.validate_dag(pieces)
    if dag_errors:
        raise ValueError("Invalid piece DAG: " + "; ".join(dag_errors))

    stop_iso = None
    if stop_time_str:
        stop_iso = parse_stop_time(stop_time_str, tz_name).isoformat()

    if starting_weekly_fraction is None and max_weekly_spend_fraction is not None:
        starting_weekly_fraction = _extract_weekly_fraction(fetch_agy_usage())

    normalized_pieces = []
    for p in pieces:
        entry: Dict[str, Any] = {
            "id": p["id"],
            "title": p["title"],
            "depends_on": p.get("depends_on", []),
            "status": "pending",
            "tests_passed": 0,
            "review_rounds": 0,
            "decision_question": None,
            "decision_resolution": None,
            "blocked_by": None,
            "wip_branch": None,
            "wip_patch": None,
            "commit_sha": None,
        }
        for opt_key in ("dev_server_cmd", "health_url", "port", "ui_routes"):
            if p.get(opt_key) is not None:
                entry[opt_key] = p[opt_key]
        normalized_pieces.append(entry)

    state = {
        "version": 1,
        "slug": slug,
        "mode": "overnight",
        "status": "running",
        "timezone": tz_name,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "stop_time_iso": stop_iso,
        "wrap_up_buffer_minutes": wrap_up_buffer_minutes,
        "max_review_rounds": max_review_rounds,
        "max_piece_minutes": max_piece_minutes,
        "max_agent_calls": max_agent_calls,
        "agent_calls_used": 0,
        "max_weekly_spend_fraction": max_weekly_spend_fraction,
        "starting_weekly_fraction": starting_weekly_fraction,
        "base_branch": base_branch,
        "branch_name": branch_name or f"night-shift/{slug}",
        "locked_scope_ids": [p["id"] for p in normalized_pieces],
        "wrap_up_reason": None,
        "pieces": normalized_pieces,
    }
    ensure_gitignore(workspace)
    save_state(workspace, state)
    append_audit(workspace, "session_started", details={"mode": "overnight", "stop_time_iso": stop_iso})
    return state


def export_wip_patch(
    workspace: Path,
    piece_id: str,
    wip_branch: Optional[str],
    max_bytes: int = 16384,
) -> Optional[str]:
    """Export a bounded git diff patch from `wip_branch` to `.night-shift/wip-<piece_id>.patch`."""
    if not wip_branch:
        return None
    rc_ref, _ = _run_git(workspace, ["rev-parse", "--verify", wip_branch])
    if rc_ref != 0:
        return None
    rc_diff, diff_out = _run_git(workspace, ["diff", f"HEAD..{wip_branch}"])
    if rc_diff != 0 or not diff_out:
        return None
    patch_rel = Path(".night-shift") / f"wip-{piece_id}.patch"
    patch_path = workspace / patch_rel
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    encoded = diff_out.encode("utf-8", errors="replace")
    if len(encoded) > max_bytes:
        patch_path.write_text(
            encoded[:max_bytes].decode("utf-8", errors="ignore") + "\n\n... [truncated]\n",
            encoding="utf-8",
        )
    else:
        patch_path.write_text(diff_out, encoding="utf-8")
    return str(patch_rel)


def init_resume_scoped(
    workspace: Path,
    resolve_ids: Optional[List[str]] = None,
    resolutions: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Transition a paused/wrapped-up shift into unlimited-time, locked-scope resume mode."""
    state = load_state(workspace)
    res_map = dict(resolutions or {})
    resolved = set(resolve_ids or []) | set(res_map.keys())
    pmap = _piece_map(state)

    # First unblock explicitly resolved decision pieces and persist answers + WIP patches
    for pid in resolved:
        if pid in pmap and pmap[pid].get("status") in ("blocked_on_decision", "needs_human_review"):
            pmap[pid]["status"] = "pending"
            pmap[pid]["decision_question"] = None
            if pid in res_map:
                pmap[pid]["decision_resolution"] = res_map[pid]
            wip_patch = export_wip_patch(workspace, pid, pmap[pid].get("wip_branch"))
            if wip_patch:
                pmap[pid]["wip_patch"] = wip_patch

    # Also export WIP patches for any pending/needs_human_review pieces in remaining scope
    for p in state.get("pieces", []):
        if p.get("status") != "completed" and p.get("wip_branch") and not p.get("wip_patch"):
            wip_patch = export_wip_patch(workspace, p["id"], p.get("wip_branch"))
            if wip_patch:
                p["wip_patch"] = wip_patch

    # Unblock any `blocked_by_dependency` pieces whose blockers are no longer blocked
    for p in state.get("pieces", []):
        if p.get("status") == "blocked_by_dependency":
            blocker = p.get("blocked_by")
            if blocker and pmap.get(blocker, {}).get("status") in ("pending", "completed"):
                p["status"] = "pending"
                p["blocked_by"] = None

    remaining_ids = [
        p["id"] for p in state.get("pieces", []) if p.get("status") != "completed"
    ]
    state["mode"] = "resume_scoped"
    state["status"] = "running"
    state["stop_time_iso"] = None
    state["wrap_up_reason"] = None
    state["agent_calls_used"] = 0
    state.pop("ending_weekly_fraction", None)
    state.pop("weekly_spend_fraction", None)
    if state.get("max_weekly_spend_fraction") is not None:
        refreshed_weekly = _extract_weekly_fraction(fetch_agy_usage(timeout_s=5.0))
        if refreshed_weekly is not None:
            state["starting_weekly_fraction"] = refreshed_weekly
    state["locked_scope_ids"] = remaining_ids
    ensure_gitignore(workspace)
    save_state(workspace, state)
    append_audit(
        workspace,
        "resume_scoped_started",
        details={"locked_scope_ids": remaining_ids, "resolved": sorted(resolved)},
    )
    return state


def _run_git(workspace: Path, args: List[str]) -> Tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=15,
        )
        return proc.returncode, (proc.stdout or proc.stderr).strip()
    except Exception as exc:
        return 1, str(exc)


def quarantine_dirty_worktree(workspace: Path, piece_id: str) -> Optional[str]:
    """If working tree is dirty, commit partial edits to `night-shift/wip-<piece_id>` and reset."""
    rc, status_out = _run_git(workspace, ["status", "--porcelain"])
    if rc != 0 or not status_out:
        return None

    rc_cur, current_branch = _run_git(workspace, ["rev-parse", "--abbrev-ref", "HEAD"])
    if rc_cur != 0 or not current_branch or current_branch == "HEAD":
        return None

    wip_branch = f"night-shift/wip-{piece_id}"
    _run_git(workspace, ["checkout", "-B", wip_branch])
    _run_git(workspace, ["add", "-A"])
    _run_git(workspace, ["commit", "-m", f"night-shift(wip): quarantine partial work for {piece_id}"])
    _run_git(workspace, ["checkout", current_branch])
    _run_git(workspace, ["reset", "--hard", "HEAD"])
    return wip_branch


def render_handoff_md(state: Dict[str, Any], diff_stat: str, head_sha: str) -> str:
    completed = [p for p in state["pieces"] if p["status"] == "completed"]
    blocked_dec = [p for p in state["pieces"] if p["status"] == "blocked_on_decision"]
    blocked_dep = [p for p in state["pieces"] if p["status"] == "blocked_by_dependency"]
    remaining = [
        p for p in state["pieces"] if p["status"] not in ("completed",)
    ]

    lines = [
        f"# Night Shift Handoff — `{state['slug']}`",
        "",
        f"- **Status**: `{state['status']}` (`{state.get('wrap_up_reason') or 'completed'}`)",
        f"- **Mode**: `{state['mode']}`",
        f"- **Branch**: `{state['branch_name']}` @ `{head_sha}` (base: `{state['base_branch']}`)",
        f"- **Timezone / Stop Time**: `{state.get('timezone')}` / `{state.get('stop_time_iso') or 'none'}`",
        f"- **Agent Calls Used**: `{state.get('agent_calls_used', 0)}` / `{state.get('max_agent_calls', 0)}`",
        *(
            [
                f"- **Weekly Quota Used**: `{state['weekly_spend_fraction']:.2%}` "
                f"(remaining: `{state.get('ending_weekly_fraction', 0):.2%}`)"
            ]
            if state.get("weekly_spend_fraction") is not None
            else []
        ),
        "",
        "## Completed Pieces",
    ]
    if completed:
        for p in completed:
            lines.append(
                f"- [x] `{p['id']}` — {p['title']} (tests: {p.get('tests_passed', 0)}, rounds: {p.get('review_rounds', 0)})"
            )
    else:
        lines.append("- None yet.")

    lines.extend(["", "## Business Decisions Needed"])
    if blocked_dec:
        for p in blocked_dec:
            lines.append(f"- [!] `{p['id']}` — {p['title']}: {p.get('decision_question') or 'Decision required'}")
            if p.get("wip_branch"):
                lines.append(f"  - WIP branch: `{p['wip_branch']}`")
    else:
        lines.append("- None.")

    if blocked_dep:
        lines.extend(["", "## Paused Due to Upstream Decision"])
        for p in blocked_dep:
            lines.append(f"- [-] `{p['id']}` — {p['title']} (waiting on `{p.get('blocked_by')}`)")

    lines.extend(["", "## Locked Scope for Resume (`resume_scoped`)"])
    if remaining:
        for p in remaining:
            lines.append(f"- `{p['id']}` ({p['status']}): {p['title']}")
    else:
        lines.append("- All pieces completed!")

    lines.extend([
        "",
        "## Git Diff Summary",
        "```text",
        diff_stat or "(no commits yet)",
        "```",
        "",
        "## Exact Resume Instructions",
        "To finish **only** the remaining scope above with **no time limit**:",
        "- Say: `Resume the Night Shift from NIGHT_SHIFT_HANDOFF.md and finish only the remaining scope`",
    ])
    return "\n".join(lines) + "\n"


def render_report_md(state: Dict[str, Any], diff_stat: str, head_sha: str) -> str:
    completed = [p for p in state["pieces"] if p["status"] == "completed"]
    blocked_dec = [p for p in state["pieces"] if p["status"] == "blocked_on_decision"]
    blocked_dep = [p for p in state["pieces"] if p["status"] == "blocked_by_dependency"]
    remaining_ready = [p for p in state["pieces"] if p["status"] in ("pending", "in_progress", "needs_human_review")]
    total = len(state["pieces"])
    latest_tests = max((int(p.get("tests_passed", 0) or 0) for p in completed), default=0)

    lines = [
        f"# Night Shift Morning Report — `{state['slug']}`",
        f"Branch: `{state['branch_name']}` (`{head_sha}`) | Base: `{state['base_branch']}` | Status: `{state['status']}`",
        "",
        f"## 1. Shipped & Verified ({len(completed)}/{total} pieces)",
    ]
    if completed:
        for p in completed:
            lines.append(
                f"- [x] `{p['id']}` {p['title']} ({p.get('tests_passed', 0)} tests passed, {p.get('review_rounds', 0)} critic rounds)"
            )
    else:
        lines.append("- No pieces completed yet.")

    lines.extend(["", "## 2. Needs Your Decision"])
    if blocked_dec:
        for p in blocked_dec:
            lines.append(f"- [!] `{p['id']}` {p['title']}: {p.get('decision_question')}")
        if blocked_dep:
            deps_str = ", ".join(f"`{p['id']}`" for p in blocked_dep)
            lines.append(f"- Blocked dependents waiting on your decision: {deps_str}")
    else:
        lines.append("- No business decisions blocking progress.")

    lines.extend(["", "## 3. Remaining Unblocked Scope"])
    if remaining_ready:
        for p in remaining_ready:
            lines.append(f"- [ ] `{p['id']}` {p['title']} (`{p['status']}`)")
    else:
        lines.append("- None.")

    lines.extend([
        "",
        "## 4. Diff & Verification Summary",
        f"- Latest full test suite passing: `{latest_tests}`",
        f"- Git diff stat (`{state['base_branch']}..HEAD`): `{diff_stat or 'no diff'}`",
        "- Live systems touched: **None** (isolated branch + fake/local environment)",
        "",
        "## 5. Next Steps (Nothing is live)",
        f"- Review changes: `git diff {state['base_branch']}..{state['branch_name']}`",
        "- Finish remaining scope (unlimited time, locked scope): `Resume the Night Shift from NIGHT_SHIFT_HANDOFF.md`",
    ])
    return "\n".join(lines) + "\n"


def wrap_up(workspace: Path, reason: str, active_piece_id: Optional[str] = None) -> Dict[str, Any]:
    """Deterministic, LLM-free wrap-up: stop daemons, quarantine WIP, write handoff + report."""
    daemon_res = daemon_ctl.stop_all(workspace)
    state = load_state(workspace)

    wip_branch = None
    if active_piece_id:
        wip_branch = quarantine_dirty_worktree(workspace, active_piece_id)
        for p in state["pieces"]:
            if p["id"] == active_piece_id and p["status"] == "in_progress":
                p["status"] = "pending"
                if wip_branch:
                    p["wip_branch"] = wip_branch

    all_done = all(p.get("status") == "completed" for p in state.get("pieces", []))
    state["status"] = "completed" if all_done else "wrapped_up"
    state["wrap_up_reason"] = reason

    start_weekly = state.get("starting_weekly_fraction")
    ending_weekly: Optional[float] = None
    weekly_spend: Optional[float] = None
    if start_weekly is not None:
        ending_weekly = _extract_weekly_fraction(fetch_agy_usage(timeout_s=5.0))
        if ending_weekly is not None:
            weekly_spend = round(max(0.0, float(start_weekly) - ending_weekly), 6)
            state["ending_weekly_fraction"] = ending_weekly
            state["weekly_spend_fraction"] = weekly_spend

    ensure_gitignore(workspace)
    save_state(workspace, state)

    _, head_sha = _run_git(workspace, ["rev-parse", "--short", "HEAD"])
    _, diff_stat = _run_git(workspace, ["diff", "--stat", f"{state['base_branch']}..HEAD"])

    handoff_path = workspace / "NIGHT_SHIFT_HANDOFF.md"
    report_path = workspace / "NIGHT_SHIFT_REPORT.md"
    handoff_path.write_text(render_handoff_md(state, diff_stat, head_sha or "unknown"), encoding="utf-8")
    report_path.write_text(render_report_md(state, diff_stat, head_sha or "unknown"), encoding="utf-8")

    audit_details: Dict[str, Any] = {"reason": reason, "wip_branch": wip_branch, "status": state["status"]}
    if ending_weekly is not None:
        audit_details["ending_weekly_fraction"] = ending_weekly
        audit_details["weekly_spend_fraction"] = weekly_spend
    append_audit(
        workspace,
        "session_wrapped_up",
        piece_id=active_piece_id,
        details=audit_details,
    )
    return {
        "status": state["status"],
        "reason": reason,
        "daemons": daemon_res,
        "wip_branch": wip_branch,
        "handoff": str(handoff_path),
        "report": str(report_path),
    }


def get_status_summary(workspace: Path) -> Dict[str, Any]:
    """Return a concise JSON-serializable status summary of the current Night Shift."""
    state = load_state(workspace)
    counts: Dict[str, int] = {}
    for p in state.get("pieces", []):
        st = p.get("status", "unknown")
        counts[st] = counts.get(st, 0) + 1
    return {
        "slug": state.get("slug"),
        "mode": state.get("mode"),
        "status": state.get("status"),
        "branch_name": state.get("branch_name"),
        "stop_time_iso": state.get("stop_time_iso"),
        "agent_calls_used": state.get("agent_calls_used", 0),
        "counts": counts,
        "pieces": [
            {
                "id": p.get("id"),
                "title": p.get("title"),
                "status": p.get("status"),
                "tests_passed": p.get("tests_passed", 0),
                "wip_branch": p.get("wip_branch"),
            }
            for p in state.get("pieces", [])
        ],
    }


def _parse_resolutions(pairs: List[str]) -> Dict[str, str]:
    resolutions: Dict[str, str] = {}
    for item in pairs:
        if "=" not in item:
            raise ValueError(f"Invalid --resolution '{item}'; expected '<piece_id>=<answer>'")
        pid, answer = item.split("=", 1)
        resolutions[pid.strip()] = answer.strip()
    return resolutions


def main() -> int:
    parser = argparse.ArgumentParser(description="Night Shift deterministic state & wrap-up manager")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Initialize a new Night Shift session")
    p_init.add_argument("--slug", required=True, help="Short slug for night-shift/<slug> branch")
    p_init.add_argument("--pieces-file", default=None, help="JSON file containing list of pieces")
    p_init.add_argument("--pieces-json", default=None, help="Inline JSON string of pieces")
    p_init.add_argument("--stop-time", default=None, help="Stop time (e.g. '06:30' or ISO)")
    p_init.add_argument("--tz", default="America/New_York", help="IANA timezone name")
    p_init.add_argument("--wrap-up-buffer", type=int, default=10)
    p_init.add_argument("--max-weekly-spend", type=float, default=None)
    p_init.add_argument("--base-branch", default="main")
    p_init.add_argument("--branch-name", default=None)

    sub.add_parser("pre-flight", help="Run deterministic isolation, git, quota, and plan checks")
    sub.add_parser("status", help="Print current Night Shift progress summary")
    sub.add_parser("validate-plan", help="Validate DAG and docs/NIGHT_SHIFT_PLAN.md alignment")

    p_abort = sub.add_parser("abort", help="Abort active shift and run deterministic wrap-up")
    p_abort.add_argument("--active-piece", default=None)

    p_dl = sub.add_parser("check-deadline", help="Check deadline & 90% quota status")
    p_dl.add_argument("--now", default=None, help="Optional ISO timestamp override")

    sub.add_parser("next-piece", help="Print next ready piece JSON")

    p_wrap = sub.add_parser("wrap-up", help="Run deterministic LLM-free wrap-up")
    p_wrap.add_argument("--reason", default="deadline_reached")
    p_wrap.add_argument("--active-piece", default=None)

    p_res = sub.add_parser("init-resume", help="Switch to unlimited-time locked-scope resume")
    p_res.add_argument("--resolve", nargs="*", default=[], help="Decision piece IDs resolved by user")
    p_res.add_argument(
        "--resolution",
        nargs="*",
        default=[],
        help="Decision answers in '<piece_id>=<answer>' format",
    )

    args = parser.parse_args()
    ws = Path(args.workspace).resolve()

    if args.cmd == "init":
        if args.pieces_file:
            pieces = json.loads(Path(args.pieces_file).read_text(encoding="utf-8"))
        elif args.pieces_json:
            pieces = json.loads(args.pieces_json)
        else:
            raise ValueError("Provide --pieces-file or --pieces-json")
        state = init_session(
            ws,
            slug=args.slug,
            pieces=pieces,
            stop_time_str=args.stop_time,
            tz_name=args.tz,
            wrap_up_buffer_minutes=args.wrap_up_buffer,
            max_weekly_spend_fraction=args.max_weekly_spend,
            base_branch=args.base_branch,
            branch_name=args.branch_name,
        )
        print(json.dumps({"slug": state["slug"], "branch_name": state["branch_name"], "pieces": len(state["pieces"])}, indent=2))
    elif args.cmd == "pre-flight":
        res = preflight.run_preflight(ws)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1
    elif args.cmd == "status":
        print(json.dumps(get_status_summary(ws), indent=2))
    elif args.cmd == "validate-plan":
        state = load_state(ws)
        pieces = state.get("pieces", [])
        dag_errs = preflight.validate_dag(pieces)
        plan_errs = preflight.validate_plan_alignment(ws, pieces)
        ok = not dag_errs and not plan_errs
        print(json.dumps({"ok": ok, "dag_errors": dag_errs, "plan_errors": plan_errs}, indent=2))
        return 0 if ok else 1
    elif args.cmd == "abort":
        state = load_state(ws)
        active = args.active_piece or next(
            (p["id"] for p in state.get("pieces", []) if p.get("status") == "in_progress"), None
        )
        print(json.dumps(wrap_up(ws, "aborted_by_user", active), indent=2))
    elif args.cmd == "check-deadline":
        state = load_state(ws)
        now_dt = datetime.fromisoformat(args.now) if args.now else None
        print(json.dumps(check_deadline(state, now_dt), indent=2))
    elif args.cmd == "next-piece":
        state = load_state(ws)
        print(json.dumps(next_ready_piece(state), indent=2))
    elif args.cmd == "wrap-up":
        print(json.dumps(wrap_up(ws, args.reason, args.active_piece), indent=2))
    elif args.cmd == "init-resume":
        res_map = _parse_resolutions(args.resolution)
        state = init_resume_scoped(ws, args.resolve, res_map)
        print(json.dumps({"mode": state["mode"], "locked_scope_ids": state["locked_scope_ids"]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
