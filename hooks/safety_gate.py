#!/usr/bin/env python3
"""PreToolUse hook: blocks live-env, prod-deploy, and destructive commands during Night Shift."""

import json
import re
import sys
from pathlib import Path
from typing import Optional, Tuple


BLOCKED_PATTERNS = [
    (r"\bgit\s+push\b.*(--force|-f)\b", "Force-pushing is blocked during Night Shift."),
    (r"\bgit\s+push\b.*\b(main|master|prod|production)\b", "Pushing to main/master/production is blocked during Night Shift."),
    (r"\bgit\s+(checkout|switch)\b.*\b(main|master)\b", "Switching to main/master is blocked during Night Shift."),
    (r"\b(firebase|vercel|netlify|flyctl|heroku|kubectl|terraform)\s+(deploy|apply|destroy)\b", "Production/cloud deploys are blocked during Night Shift."),
    (r"\brm\s+-rf\s+(/|~|\$HOME)\b", "Destructive root/home deletion is blocked."),
    (r"\b(psql|mysql|mongosh|redis-cli)\b.*(-h|--host)\s*(?!localhost|127\.0\.0\.1|0\.0\.0\.0)\S+", "Connecting to non-local databases is blocked during Night Shift."),
    (r"\b(sendmail|mailx|aws\s+ses\s+send-email)\b", "Sending real external emails is blocked during Night Shift."),
]


def find_active_workspace(payload: dict) -> Optional[Path]:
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
                if data.get("status") in ("running", "wrapping_up"):
                    return ws
            except (json.JSONDecodeError, OSError):
                pass
    return None


def evaluate_command(command: str) -> Tuple[str, Optional[str]]:
    for pattern, reason in BLOCKED_PATTERNS:
        if re.search(pattern, command, re.IGNORECASE):
            return "deny", f"[Night Shift Safety Gate] {reason}"
    return "allow", None


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        print(json.dumps({"decision": "allow"}))
        return 0

    if not find_active_workspace(payload):
        print(json.dumps({"decision": "allow"}))
        return 0

    tool_call = payload.get("toolCall") or {}
    args = tool_call.get("args") or {}
    cmd = args.get("CommandLine") or ""
    decision, reason = evaluate_command(cmd)
    if decision == "deny":
        print(json.dumps({"decision": "deny", "reason": reason}))
    else:
        print(json.dumps({"decision": "allow"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
