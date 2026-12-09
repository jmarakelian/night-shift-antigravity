# Decision Log — The Night Shift

Chronological record of architectural, safety, and token-efficiency decisions made while building **The Night Shift** plugin, including the rationale for each choice.

---

## 1. Packaging as a Global Antigravity Plugin
- **Decision**: Package as an Antigravity plugin (`plugin.json` + `skills/` + `agents/` + `rules/AGENTS.md` + `hooks.json` + `workflows/` + `scripts/`), developed in this repo and symlinked to `~/.gemini/config/plugins/night-shift`.
- **Why**: Works across *any* workspace/chat (including greenfield projects) without duplicating scripts per repo, while keeping source control and tests centralized here.

## 2. Built-in Multi-Agent Critics + Optional External CLI
- **Decision**: Use Antigravity's `run_workflow` with 3 parallel adversarial breakers + an independent Critic by default, plus optional `scripts/external_review.sh` shelling out to `codex` CLI if installed.
- **Why**: Zero hard dependency on external API keys/CLIs, while still supporting an independent Codex second opinion when available.

## 3. Dependency-DAG Scheduling & Non-Halting Business Decision Gate
- **Decision**: Pieces in `docs/NIGHT_SHIFT_PLAN.md` and `.night-shift/state.json` declare `depends_on` edges. When a piece hits a business decision (`blocked_on_decision`) or circuit breaker (`needs_human_review`), `block_piece_and_dependents()` pauses **only** that piece and its transitive dependents (`blocked_by_dependency`).
- **Why**: In 8–10 hour multi-feature shifts, one ambiguous product question must not halt independent features.

## 4. Clean-Baseline Quarantine (`night-shift/wip-<piece_id>`)
- **Decision**: Before moving from a blocked/failed piece to an independent piece, `quarantine_dirty_worktree()` commits partial edits to `night-shift/wip-<piece_id>` and resets the active branch to the last green commit.
- **Why**: Prevents broken or half-written edits from bleeding into independent pieces and breaking their test suites.

## 5. Deterministic, LLM-Free Wrap-Up & Morning Report
- **Decision**: `scripts/night_shift_state.py wrap-up` runs in pure Python with **zero LLM calls** — stopping daemons, quarantining WIP, and generating `NIGHT_SHIFT_HANDOFF.md` and `NIGHT_SHIFT_REPORT.md`.
- **Why**: Guarantees clean teardown and a complete handoff/report even if the primary model or external CLI hits a hard rate-limit or network error.

## 6. Process-Group Daemon Control & `caffeinate -ims`
- **Decision**: `scripts/daemon_ctl.py` launches local servers in new sessions (`start_new_session=True`), tracks PID/PGID/port in `.night-shift/daemons.json`, tears down entire process groups (`os.killpg`), and supports `caffeinate -ims -w <PID>` on macOS.
- **Why**: Prevents orphan child workers (Vite/Node/uvicorn) from holding ports across pieces, and keeps CPU/disk/network awake overnight while letting the display sleep.

## 7. Live Quota via `agy usage --json` + Relative Weekly Budget + `max_agent_calls = 0` Default
- **Decision**: Query `agy usage --json` for real `weekly` and `5h` `remaining_fraction` + `reset_time`. Wrap up immediately at ≥90% weekly usage (`remaining_fraction <= 0.10`) or when `max_weekly_spend_fraction` is reached; for ≥90% 5-hour usage, pause until `reset_time` if it refreshes before `stop_time_iso`, else wrap up. Default `max_agent_calls` to `0` (disabled unless explicitly set).
- **Why**: Smoke Test #1 showed 3 simple pieces used 55/60 calls while real `agy` quota barely moved; an arbitrary call-count cap would choke 8–10 hour runs. Live `agy usage --json` + relative weekly budgets adapt automatically to whatever quota remains at shift start.

## 8. Three-Tiered Execution & Severity-Gated Checkers
- **Decision**: Shift planning on High tier; Builder & Critic on Medium (`inherit`); 3 parallel Breakers on Low (`flash`). Breakers and Critic only fail for real bugs, failing/cheated tests, security/isolation breaches, violated acceptance criteria, or >400-line bloat — never style nitpicks.
- **Why**: Cuts token burn on parallel adversarial checks without sacrificing build or final-review quality.

## 9. Token-Efficiency, Modularity & Anti-Loop Confinements
- **Decision**: Enforce soft/hard file size limits (250 / 400 lines), `scripts/repo_search.py` search-before-read, heavy modularity (zero helper overlap), a hard 6-step read/search cap before coding, two-strike strategy pivot, no-progress early exit (identical diff + blocker across 2 rounds), targeted-first testing (preserving failure tracebacks), and zero-cheat test invariants.
- **Why**: Prevents context-window bloat, fix-loop thrashing, and wasted weekly quota over 8–10 hour runs.

## 10. Zero-Token Regression Gate & Diff-Only Checker Scoping
- **Decision**: `BUILD_SCHEMA` checks `all_tests_passed` first (bouncing failing tests straight back to the Builder without calling Breakers/Critic). When tests pass, Breakers and Critic inspect **only** the current piece's `git diff` and new files, and every fixed breaker bug gets a permanent regression unit test.
- **Why**: Unit tests already regression-verify prior pieces for 0 tokens; AI checkers shouldn't re-audit old code.

## 11. `main` / `dev` / `night-shift/<slug>` Branching & `.gitignore` Hygiene
- **Decision**: Keep `main` for live production, `dev` for integration, and branch `night-shift/<slug>` from `dev`. `ensure_gitignore()` ignores `.night-shift/` and `.DS_Store`; `hooks/safety_gate.py` blocks `git checkout`/`switch`/`push` on `main`/`master`, prod deploys, non-local DBs, and real email CLIs.
- **Why**: Keeps `dev` and `main` clean until morning review, while `safety_gate.py` enforces strict isolation mechanically.

## 12. Permission Warm-Up & Auto-Approvable Command Shapes
- **Decision**: Phase 2 warms up `git status`, `agy usage --json`, the test runner, and `daemon_ctl.py status` while the user is present; `rules/AGENTS.md` forbids `$(...)`, backticks, `$VAR`, `{a,b}`, and wrapper binaries in `run_command`.
- **Why**: In Smoke Test #1, `piece-3` stalled overnight waiting on a UI command approval prompt. Prefix-matchable commands + pre-flight warm-up prevent unattended stalls.

## 13. Scoped Resume Call Reset & Round-Level Audit Telemetry
- **Decision**: `init_resume_scoped()` resets `agent_calls_used = 0` and clears `stop_time_iso` while locking `locked_scope_ids` to unfinished pieces. `workflows/night_shift_orchestrator.py` logs `round_duration_s`, `failed_checkers`, and `failure_summary` to `.night-shift/audit.jsonl`.
- **Why**: Prevents resumed runs from inheriting the prior shift's call count and gives future retrospective skills actionable per-round telemetry.
