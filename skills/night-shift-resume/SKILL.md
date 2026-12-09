---
name: night-shift-resume
description: >-
  Resume a paused or wrapped-up Night Shift from NIGHT_SHIFT_HANDOFF.md and
  .night-shift/state.json with NO time limit, but STRICTLY locked scope limited
  only to the unfinished pieces from the original shift. Use when the user asks
  to resume, continue, or finish what didn't fit in the overnight window.
---

# Night Shift Scoped Resume (No Time Limit, Locked Scope)

1. Read `NIGHT_SHIFT_HANDOFF.md` and `.night-shift/state.json` in the workspace.
2. Check if any `blocked_on_decision` pieces were answered by the user.
3. Run:
   ```bash
   python3 <plugin_root>/scripts/night_shift_state.py init-resume --resolve <resolved_piece_ids...> --resolution "<piece_id>=<user_answer>"
   ```
   This sets `mode: "resume_scoped"`, clears `stop_time_iso` (no time limit), persists decision resolutions + WIP patches, and locks `locked_scope_ids` strictly to unfinished pieces.
4. **Enforce Strict Scope Lock**: Do **not** add new features or out-of-scope refactors. Only build and verify pieces in `locked_scope_ids`.
5. Run `workflows/night_shift_orchestrator.py` via `run_workflow` (passing `Args={"workspace": "<ws>", "plugin_root": "<plugin_root>"}`) until all remaining unblocked pieces pass the 3-checker + critic loop.
6. Present the updated `NIGHT_SHIFT_REPORT.md` and confirm zero daemons are left running.
