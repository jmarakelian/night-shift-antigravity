#!/usr/bin/env python3
"""PreInvocation hook: checks Night Shift deadline & 90% quota guard before each model turn."""

import json
import sys
from pathlib import Path
from typing import Optional

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import night_shift_state  # noqa: E402


def find_active_state_workspace(payload: dict) -> Optional[Path]:
    candidates = []
    if payload.get("cwd"):
        candidates.append(Path(payload["cwd"]))
    for wp in payload.get("workspacePaths") or []:
        candidates.append(Path(wp))

    for ws in candidates:
        state_file = ws / ".night-shift" / "state.json"
        if state_file.exists():
            try:
                data = json.loads(state_file.read_text(encoding="utf-8"))
                if data.get("status") == "running":
                    return ws
            except (json.JSONDecodeError, OSError):
                pass
    return None


def evaluate_pre_invocation(workspace: Path) -> dict:
    state = night_shift_state.load_state(workspace)
    dl = night_shift_state.check_deadline(state)
    if not dl.get("should_stop"):
        return {}

    reason = dl.get("reason") or "deadline_reached"
    msg = (
        f"[NIGHT SHIFT WRAP-UP REQUIRED — reason: {reason}] "
        "Do NOT start any new pieces. Immediately run deterministic wrap-up: "
        "`python3 <PLUGIN_OR_REPO>/scripts/night_shift_state.py wrap-up --reason "
        f"{reason}` (which stops all daemons, quarantines any partial WIP, and writes "
        "NIGHT_SHIFT_HANDOFF.md + NIGHT_SHIFT_REPORT.md), then present the 1-page morning report."
    )
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": msg,
                }
            }
        ]
    }


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        print("{}")
        return 0

    ws = find_active_state_workspace(payload)
    if not ws:
        print("{}")
        return 0

    try:
        out = evaluate_pre_invocation(ws)
        print(json.dumps(out))
    except Exception:
        print("{}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
