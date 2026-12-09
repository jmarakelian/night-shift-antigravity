# Project Continuity Guide — The Night Shift (`night-shift`)

This repository contains **The Night Shift** Antigravity plugin, symlinked globally at `~/.gemini/config/plugins/night-shift`.

## Continuing Work in a New Chat
1. Read [docs/CONSIDERATIONS_AND_INTENT.md](docs/CONSIDERATIONS_AND_INTENT.md) for the project's goals, runtime constraints, and known open items.
2. Read [docs/DECISIONS.md](docs/DECISIONS.md) for the full log of architectural decisions and *why* each one was made.
3. Keep `docs/DECISIONS.md` updated whenever you make a new architectural or workflow change.

## Verification
Run the plugin unit test suite after any edit:
```bash
python3 -m unittest discover -s tests -v
```

## Key Components
- `plugin.json`, `README.md`, `rules/AGENTS.md` — Plugin manifest and always-on active-shift invariants.
- `skills/night-shift/SKILL.md` & `skills/night-shift-resume/SKILL.md` — Main shift and locked-scope resume workflows.
- `agents/night-shift-*.md` — 3 parallel adversarial breakers (`edge`, `security`, `ux`) + independent `critic`.
- `workflows/night_shift_orchestrator.py` — `run_workflow` piece loop, parallel breakers, critic loop, and wrap-up trigger.
- `scripts/night_shift_state.py`, `scripts/daemon_ctl.py`, `scripts/repo_search.py`, `scripts/external_review.sh` — Deterministic state/DAG/quota/wrap-up, daemon process-group control, and fast repo search.
- `hooks.json`, `hooks/safety_gate.py`, `hooks/deadline_watcher.py` — `PreToolUse` live-env safety gate and `PreInvocation` deadline watcher.
