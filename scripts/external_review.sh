#!/usr/bin/env bash
# Optional external CLI reviewer wrapper for The Night Shift.
# Runs `codex` (or `claude` if configured) for an independent second opinion when installed.
# Exits 0 cleanly with a skip notice if no external reviewer CLI is available.

set -euo pipefail

PIECE_ID="${1:-unknown}"
SUMMARY="${2:-Review current Night Shift git diff for bugs, security, and isolation.}"

if command -v codex >/dev/null 2>&1; then
  echo "[night-shift] Running external Codex CLI review for ${PIECE_ID}..."
  codex exec "Review the current git diff for piece '${PIECE_ID}'. Focus on bugs, edge cases, security, and live-env isolation. Context: ${SUMMARY}. Output STATUS: PASS or FAIL with concise findings." || true
  exit 0
fi

echo "[night-shift] External codex CLI not found; using built-in Night Shift Critic only."
exit 0
