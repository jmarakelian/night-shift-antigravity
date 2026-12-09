# The Night Shift — Always-On Safety, Quality & Token-Efficiency Rules

When a Night Shift session is active (`.night-shift/state.json` exists with `"status": "running"` or `"status": "wrapping_up"`):

## 1. Plan-First & Scope Discipline
- Never write application code before `docs/NIGHT_SHIFT_PLAN.md` is approved by the user.
- In `resume_scoped` mode, **only** execute pieces listed in `locked_scope_ids` from `NIGHT_SHIFT_HANDOFF.md` / `.night-shift/state.json`. Do not add new features or expand scope.
- **Diff-Footprint Discipline**: Touch only files required for the current `piece_id`. No drive-by refactors, no unrequested dependencies, and flag diffs > 600 insertions unless justified in the plan.

## 2. Strict Live-Environment Isolation
- Never touch production databases, live customer emails, live payment processors, or production deploy targets.
- Work exclusively on a dedicated `night-shift/<slug>` branch, never directly on `main` or `master`.
- Use isolated local/fake databases, `.env.nightshift`, and mocked email/webhook adapters for all tests and localhost verification.

## 3. Non-Halting Business Decision Gate
- If a piece requires a business, pricing, legal, or ambiguous product decision, **never guess**.
- Log the decision in `.night-shift/state.json` (`blocked_on_decision`), block only its transitive dependents (`blocked_by_dependency`), quarantine any partial edits to `night-shift/wip-<piece_id>`, and continue working on independent ready pieces.

## 4. Token-Efficiency, Modularity & Anti-Loop Confinements
- **Search-Before-Read & `repo_search.py`**: Use `python3 <plugin_root>/scripts/repo_search.py <terms...>` or `rg -n` to locate symbols before reading. Read only targeted ranges (`StartLine`/`EndLine` ≤ 150 lines). Never read lockfiles, `dist/`, `node_modules/`, or full log dumps.
- **File Size Limits**: Keep source files modular — **soft limit: 250 lines**, **hard limit: 400 lines** (split into focused modules if a file approaches 400 lines unless explicitly justified in the plan).
- **Heavy Modularity / Zero Overlap**: Before writing a new helper, search the repo for existing utilities and reuse/extend them. Never recreate overlapping logic in multiple files.
- **Hard 6-Step Action-First Cap**: Builders must locate target files and begin editing or writing tests within a **hard limit of 6** read/search steps. Keep status updates terse.
- **Two-Strike Strategy Pivot**: If the same test or error fails twice with the same approach, stop repeating it — inspect the root cause (`git diff`), switch strategy, or escalate to `blocked_on_decision` / `needs_human_review`.
- **Targeted-First Testing**: Iterate on the current piece's test file using concise output (e.g. `pytest -q --tb=short`) so passing noise doesn't flood context while **preserving full failure tracebacks and assertions**. Run the full test suite once before Critic review; every fixed breaker bug must get a permanent regression unit test.
- **Diff-Only Checker Scoping**: Prior pieces are regression-verified by the full unit test suite (0 tokens). Breakers and Critic inspect **only** the current piece's `git diff` and new files.
- **Zero-Cheat Invariant**: Never skip (`@skip`, `.skip`), delete, or weaken assertions to make a test pass, and never hardcode fake/stub responses in production paths.
- **Auto-Approvable Command Shapes**: Never use `$(...)`, backticks, `$VAR`, `{a,b}`, or wrapper binaries (`env`, `xargs`, `eval`, `sudo`) in `run_command` so prefix-based "Always Allow" grants never re-prompt overnight.
- **Three-Tiered Execution**: Shift planning uses High effort/tier; piece coding & Critic review use Medium (`inherit`); the 3 parallel adversarial breakers use Low (`flash`).

## 5. Deadline & Graceful Wrap-Up
- Never start a new piece when within the wrap-up buffer of `stop_time_iso` (in `overnight` mode) or when quota reaches 90% / relative weekly budget.
- Always terminate tracked local daemons (`scripts/daemon_ctl.py stop-all`) and run deterministic wrap-up (`scripts/night_shift_state.py wrap-up`) before finishing.
