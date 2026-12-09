![The Night Shift](assets/banner.png)

# The Night Shift (`night-shift`)

[![Tests](https://github.com/jmarakelian/night-shift-antigravity/actions/workflows/tests.yml/badge.svg)](https://github.com/jmarakelian/night-shift-antigravity/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

An **Antigravity plugin** for autonomous, multi-hour (8–10h or time-boxed) software builds with plan-first approval, strict live-environment isolation, adversarial multi-agent verification, and deterministic handoffs.

> **Plain-English prompt → Written Plan (approved by you) → Isolated Piece-by-Piece Build → Tests + Live App UX Use-Case Testing + 3 Parallel AI Checkers + Critic Review → Timezone-Aware Deterministic Wrap-Up & One-Page Morning Report.**

---

## Features

- **Plan-First & Dependency DAG**: Generates `docs/NIGHT_SHIFT_PLAN.md` with explicit `depends_on` edges and waits for your approval before writing application code.
- **Non-Halting Business Decision Gate**: If a piece hits an ambiguous product, pricing, or legal decision, the agent never guesses — it pauses **only** that piece and its transitive dependents, quarantines partial edits to `night-shift/wip-<piece_id>`, and keeps building independent pieces.
- **Strict Live-Environment Isolation**: Works on a dedicated `night-shift/<slug>` branch (from `dev` or `main`) using fake/local DBs and mocked email. A `PreToolUse` safety hook (`hooks/safety_gate.py`) hard-blocks prod deploys, force-pushes, switching to `main`/`master`, non-local DB hosts, and real email CLIs.
- **Three-Tiered Verification Loop**:
  - **Zero-Token Regression Gate**: Runs your unit/integration test suite first; failing tests bounce straight back to the Builder without spending breaker/critic tokens.
  - **3 Parallel Adversarial Breakers** (Low/Flash tier, scoped to the current `git diff`): `edge`, `security`, and `ux`.
  - **Independent Critic** looping until `PASS`, decision escalation, or circuit breaker.
- **Timezone-Aware Deadline & Live Quota Guard**:
  - Set any stop time in your timezone (e.g., `06:30 America/New_York` or `17:00 America/Los_Angeles`) with a configurable wrap-up buffer.
  - Polls `agy usage --json` for live 5-hour and weekly quota: wraps up at ≥90% weekly usage or your optional **relative weekly budget** (`max_weekly_spend_fraction`), and pauses until reset if the 5-hour window refreshes before your cutoff.
  - **Deterministic, LLM-Free Wrap-Up**: Pure Python (`scripts/night_shift_state.py` + `scripts/daemon_ctl.py`) stops all local server process groups, releases macOS `caffeinate`, quarantines any dirty WIP, and writes `NIGHT_SHIFT_HANDOFF.md` + `NIGHT_SHIFT_REPORT.md` — even under a hard rate limit.
- **Unlimited-Time Scoped Resume**: Pick up where a shift paused with **no time limit** and **strictly locked scope** limited to the unfinished pieces from `NIGHT_SHIFT_HANDOFF.md`.

---

## Installation (Antigravity)

**Prerequisites:** [Antigravity](https://antigravity.google), Python 3.10+, and `git` (`caffeinate` is used automatically when available on macOS).

Clone the repository and symlink it into your Antigravity plugins directory:

```bash
git clone https://github.com/jmarakelian/night-shift-antigravity.git
ln -sfn "$(pwd)/night-shift-antigravity" "$HOME/.gemini/config/plugins/night-shift"
```

Antigravity discovers the plugin automatically (no restart required). You can view or toggle **The Night Shift** anytime on the **Customizations** page in Antigravity.

---

## What It Adds

### Skills
| Skill | Purpose |
| :--- | :--- |
| `night-shift` | Full workflow: plain-English intake → `docs/NIGHT_SHIFT_PLAN.md` approval → pre-flight & permission warm-up → autonomous `run_workflow` execution → morning report & handoff. |
| `night-shift-resume` | Reads `NIGHT_SHIFT_HANDOFF.md` & `.night-shift/state.json`, unlocks any answered business decisions, and finishes **only** the remaining unfinished pieces with **no time limit**. |

### Subagents
- `night-shift-breaker-edge` — Boundary inputs, race conditions, and state corruption.
- `night-shift-breaker-security` — Auth, injection, secret hygiene, and live-environment isolation.
- `night-shift-breaker-ux` — Live app use-case testing, API/UI contracts, test quality, and >400-line file bloat.
- `night-shift-critic` — Final severity-gated Antigravity reviewer.

### Always-On Hooks & Rules (Active Only During a Shift)
- `hooks/safety_gate.py` (`PreToolUse` on `run_command`) & `hooks/deadline_watcher.py` (`PreInvocation`) only activate when `.night-shift/state.json` has `"status": "running"`.
- `rules/AGENTS.md` enforces modular file sizes (250 soft / 400 hard lines), `scripts/repo_search.py` search-before-read, a 6-step read/search cap, two-strike strategy pivots, and zero-cheat test invariants.

---

## How to Use

1. **Open your target project folder** in Antigravity (existing repo or empty folder for greenfield projects).
2. **Start a shift** with your goal, stop time + timezone, and optional relative weekly quota cap:
   ```text
   Start a Night Shift: <describe what to build> until 6:30 AM America/New_York, max 25% weekly quota
   ```
3. **Approve the plan**: Review `docs/NIGHT_SHIFT_PLAN.md` and approve it. During Phase 2 pre-flight, click **Always Allow** on the baseline tool prefixes (`git`, `pytest`/`npm test`, `agy usage --json`) so unattended execution won't pause for UI prompts.
4. **Review in the morning**: Check `NIGHT_SHIFT_REPORT.md` for what shipped, any `blocked_on_decision` questions, and `git diff`. Nothing is ever merged to `main` or deployed automatically.
5. **Finish remaining work (optional)**:
   ```text
   Resume the Night Shift from NIGHT_SHIFT_HANDOFF.md and finish only the remaining scope
   ```

### Example Morning Report (`NIGHT_SHIFT_REPORT.md`)

```markdown
# Night Shift Morning Report — `bookmark-vault`

- **Branch:** `night-shift/bookmark-vault` (`HEAD: a4f2c19`)
- **Status:** `wrapped_up` (cutoff reached at `06:30 America/New_York`)
- **Latest Test Suite:** `33` passing, `0` failing

| Piece | Status | Notes |
| :--- | :--- | :--- |
| `piece-1` Core API & DB | `completed` | Critic `PASS` after 1 round |
| `piece-2` Billing Tier Gate | `blocked_on_decision` | Needs pricing decision (WIP quarantined to `night-shift/wip-piece-2`) |
| `piece-3` Pro Export UI | `blocked_by_dependency` | Waiting on `piece-2` |
| `piece-4` Full-Text Search | `completed` | Critic `PASS`, all edge/security checks clean |
```

---

## Running Plugin Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## License

MIT — see [LICENSE](LICENSE).
