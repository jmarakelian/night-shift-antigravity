---
name: night-shift
description: >-
  Run an autonomous, time-boxed overnight build & verification shift ("The Night Shift").
  Use when the user gives a plain-English goal for an overnight or 8-10 hour build,
  wants a written plan to approve first, wants isolated piece-by-piece building with
  3 AI checkers + critic review + live app UX testing, and wants a
  timezone-aware stop time with a deterministic morning report and handoff.
---

# The Night Shift

Execute multi-hour autonomous builds safely, without touching live systems, and wrap up cleanly at the user's chosen stop time.

## Phase 1: Plain-English Intake & Written Plan (Approval Gate)
1. Ask/confirm two things if not already specified:
   - **Stop time & timezone** (e.g. `06:30 America/New_York`, default wrap-up buffer: `10` minutes), and optional **relative weekly quota cap** (e.g. `max_weekly_spend_fraction=0.25` to stop if the shift uses 25% of weekly quota).
   - **Isolation target** (local SQLite/Docker/emulator, mocked email/webhooks, `.env.nightshift`).
2. Write `docs/NIGHT_SHIFT_PLAN.md` breaking the work into ordered **Pieces** with:
   - `id` (e.g. `piece-1`), `title`, `depends_on` (dependency DAG edges so a blocked piece only pauses its transitive dependents)
   - Acceptance criteria & dedicated test plan
   - Localhost/browser verification steps (if web/API)
3. **STOP and get user approval** on `docs/NIGHT_SHIFT_PLAN.md` before writing application code.

## Phase 2: Pre-Flight & Isolation Setup
1. **Active Workspace**: Ensure the target project folder is open as your active Antigravity workspace so `run_workflow` subagents and hooks operate directly inside it.
2. **Greenfield / From-Scratch Repos**: If the workspace has no git repo yet, run `git init && git branch -M main` and create an initial commit (plus a `dev` branch if using `main` + `dev`) before starting. Make `piece-1` scaffold the project, test runner, and `/api/health` endpoint.
3. **Permission Warm-Up (Before Leaving Unattended)**: Run one quick baseline command for each core prefix (`git status`, `agy usage --json`, the project test runner, and `python3 <plugin_root>/scripts/daemon_ctl.py status`) while the user is present so they can click **"Always Allow"** once and prevent overnight UI approval stalls.
4. Create/switch to a dedicated branch from `dev` (or `main` if no `dev` exists): `git checkout -b night-shift/<slug>` (never work directly on `main`/`master`).
5. Verify clean baseline (`git status --porcelain` is empty, baseline tests pass, isolated fake DB/mock env is active).
6. Run deterministic pre-flight & initialize `.night-shift/state.json` via CLI:
   ```bash
   python3 <plugin_root>/scripts/night_shift_state.py pre-flight
   python3 <plugin_root>/scripts/night_shift_state.py init --slug <slug> --pieces-file <pieces.json> --stop-time <HH:MM> --tz <IANA_TZ>
   ```
7. On macOS, optionally start `caffeinate -ims -w <PID>` via `scripts/daemon_ctl.py caffeinate` so the Mac stays awake overnight (display may sleep).

## Phase 3: Autonomous Piece-by-Piece Execution
1. Launch `workflows/night_shift_orchestrator.py` via `run_workflow` (passing `Args={"workspace": "<ws>", "plugin_root": "<plugin_root>"}`).
2. For web/UI pieces that need live interactive browser breaking, also use the `browser` subagent against `localhost` after starting the server via `scripts/daemon_ctl.py start`, then stop it with `scripts/daemon_ctl.py stop-all`.
3. If a **business decision** arises, the orchestrator logs it, blocks only its transitive dependents, quarantines partial edits to `night-shift/wip-<piece_id>`, and continues independent pieces.

## Phase 4: Morning Report & Handoff
1. Ensure deterministic wrap-up ran: `python3 <plugin_root>/scripts/night_shift_state.py wrap-up --reason <reason>`.
2. Present the one-page summary from `NIGHT_SHIFT_REPORT.md` and link `NIGHT_SHIFT_HANDOFF.md`.
3. Remind the user nothing was deployed or sent to live systems.
