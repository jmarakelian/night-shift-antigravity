# Intentions & Considerations — The Night Shift

## 1. Core Intentions for the System
- **Autonomous Multi-Hour Execution (Any Time of Day)**: Run 8–10 hour (or 30-minute) autonomous build & verification shifts with any deadline in the user's timezone (`America/New_York`, etc.), wrapping up cleanly before the cutoff.
- **Plan-First Control**: Always produce `docs/NIGHT_SHIFT_PLAN.md` with a dependency DAG and get explicit user approval before writing application code.
- **Strict Live-Environment Isolation**: Never touch production databases, live customer emails, live payment processors, or `main`/`master`. All work happens on `night-shift/<slug>` (branched from `dev` or `main`) using fake/local DBs and mocked adapters.
- **Adversarial Verification**: Every piece gets dedicated unit/integration tests, `localhost` + `browser` subagent verification (for web UIs), 3 parallel AI breakers (`edge`, `security`, `ux`), and an independent Critic loop (with optional `codex` CLI review).
- **Non-Halting Business Decisions**: Never guess on product, pricing, or legal decisions — pause only the blocked piece and its transitive dependents, quarantine WIP, and keep building independent pieces.
- **Hyper-Detailed Handoff & Scoped Resume**: Produce a 1-page `NIGHT_SHIFT_REPORT.md` and `NIGHT_SHIFT_HANDOFF.md` at wrap-up. Support `night-shift-resume` to finish **only** the remaining unfinished scope with **no time limit**.
- **Greenfield & Existing Repos**: Support both existing codebases and brand-new projects from scratch (scaffolding git + test runner + `/api/health` in `piece-1`).
- **Future Self-Improvement Loop**: Capture structured per-piece and per-round telemetry in `.night-shift/audit.jsonl` so future retrospective/optimizer skills can analyze bottlenecks and token waste.

---

## 2. Runtime & Operational Considerations
- **UI Command Approval Stalls**: Unapproved `run_command` prefixes or shell expansions (`$(...)`, `$VAR`) pause unattended runs in Antigravity UI. Mitigated via Phase 2 Permission Warm-Up and auto-approvable command shapes.
- **Subagent Workspace Inheritance**: `run_workflow` subagents inherit the active Antigravity workspace. Always open the target project folder as the active workspace before starting a Night Shift.
- **Quota & Rate-Limit Resilience**: Uses `agy usage --json` for live 5-hour/weekly quota checks + relative weekly spend caps (`max_weekly_spend_fraction`), and pure-Python wrap-up so hard rate limits never prevent clean shutdown.
- **macOS Sleep & Zombie Daemons**: `daemon_ctl.py` tracks process groups (`os.killpg`) and supports `caffeinate -ims` so neither sleep nor orphan servers break overnight runs.
- **Early Completion**: If all ready pieces finish before the stop time, the orchestrator exits immediately, stops daemons/caffeinate, sets `status: "completed"`, and writes the final report without wasting tokens.

---

## 3. Observed Smoke-Test Findings & Open Items
- **Smoke Test #1 (`night-shift-incident-status-page-test`)**:
  - Validated `piece-1` → `piece-2` → `piece-3`, Edge Checker catching real bugs in R1, deadline wrap-up, `night-shift/wip-piece-3` quarantine, and `night-shift-resume` completion (`38` pytest tests passing).
  - *Caught & Fixed*: Detached `piece` dict mutation bug on state reload; subagent workspace scoping; `agent_calls_used` reset on resume; `max_agent_calls = 0` default; UI permission warm-up rule; `.DS_Store` gitignore.
  - *Minor Open Item*: `NIGHT_SHIFT_REPORT.md` currently sums `tests_passed` across pieces (`10+36+38=84`) instead of reporting the latest cumulative suite count, and `NIGHT_SHIFT_HANDOFF.md`/`NIGHT_SHIFT_REPORT.md` are left in the branch unless `.gitignore`d.
- **Smoke Test #2 (`night-shift-bookmark-vault-test` — Scaffolded, Pending Execution)**:
  - Designed to test TypeScript/Express/Vite, intentional `blocked_on_decision` on `piece-2` → `blocked_by_dependency` on `piece-3` while independent `piece-4` continues, and measure token/speed gains from diff-only checker scoping.
- **Future Expansion**: Build a Night Shift Retrospective / Optimizer skill once Smoke Test #2's `audit.jsonl` is collected.
