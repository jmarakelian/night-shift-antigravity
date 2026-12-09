# The Night Shift (`night-shift`)

An Antigravity plugin for **8–10 hour autonomous overnight builds**:

- **Plan-First Approval**: Writes `docs/NIGHT_SHIFT_PLAN.md` with a dependency DAG (`depends_on`) before touching code.
- **Strict Isolation**: Works on `night-shift/<slug>` with fake/local DBs and mocked email; `hooks/safety_gate.py` (`PreToolUse`) blocks prod deploys, force-pushes, non-local DBs, and real email CLIs.
- **3 AI Checkers + Critic Loop**: Every piece gets tests, localhost/browser verification, 3 parallel adversarial breakers (`edge`, `security`, `ux`), and an independent critic loop (plus optional `codex` CLI review).
- **Non-Halting Business Decisions**: If one piece needs a business decision, only that piece and its transitive dependents pause; partial edits are quarantined to `night-shift/wip-<piece_id>` and independent pieces keep running.
- **Timezone-Aware Deterministic Wrap-Up**: At your stop time (or 90% quota guard), pure Python (`scripts/night_shift_state.py`) stops all daemons (`scripts/daemon_ctl.py`), writes `NIGHT_SHIFT_HANDOFF.md`, and generates a one-page `NIGHT_SHIFT_REPORT.md` — even if an LLM is rate-limited.
- **Unlimited-Time Scoped Resume**: `night-shift-resume` finishes only the remaining unfinished pieces with no time limit and locked scope.
