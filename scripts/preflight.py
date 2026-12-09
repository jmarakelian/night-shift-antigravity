#!/usr/bin/env python3
"""Pre-flight, DAG validation, and plan-alignment checks for The Night Shift."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Set


def validate_dag(pieces: List[Dict[str, Any]]) -> List[str]:
    """Validate piece IDs, `depends_on` references, and acyclicity.

    Returns a list of human-readable error strings (empty when valid).
    """
    errors: List[str] = []
    seen: Set[str] = set()
    adj: Dict[str, List[str]] = {}

    for idx, piece in enumerate(pieces):
        pid = piece.get("id")
        if not pid or not isinstance(pid, str):
            errors.append(f"Piece at index {idx} is missing a valid string 'id'.")
            continue
        if pid in seen:
            errors.append(f"Duplicate piece id '{pid}'.")
            continue
        seen.add(pid)
        deps = piece.get("depends_on") or []
        if not isinstance(deps, list):
            errors.append(f"Piece '{pid}' has non-list 'depends_on'.")
            deps = []
        adj[pid] = list(deps)

    for pid, deps in adj.items():
        for dep in deps:
            if dep == pid:
                errors.append(f"Piece '{pid}' cannot depend on itself.")
            elif dep not in seen:
                errors.append(f"Piece '{pid}' depends on unknown piece '{dep}'.")

    # Cycle detection via 3-color DFS (0=unvisited, 1=visiting, 2=visited)
    color: Dict[str, int] = {pid: 0 for pid in adj}

    def _dfs(node: str, stack: List[str]) -> bool:
        color[node] = 1
        stack.append(node)
        for dep in adj.get(node, []):
            if dep not in color:
                continue
            if color[dep] == 1:
                cycle_start = stack.index(dep)
                cycle_path = " -> ".join(stack[cycle_start:] + [dep])
                errors.append(f"Dependency cycle detected: {cycle_path}")
                return True
            if color[dep] == 0 and _dfs(dep, stack):
                return True
        stack.pop()
        color[node] = 2
        return False

    for pid in adj:
        if color[pid] == 0:
            _dfs(pid, [])

    return errors


def validate_plan_alignment(workspace: Path, pieces: List[Dict[str, Any]]) -> List[str]:
    """Verify every piece ID in state/spec has a matching heading in docs/NIGHT_SHIFT_PLAN.md."""
    plan_path = workspace / "docs" / "NIGHT_SHIFT_PLAN.md"
    if not plan_path.exists():
        return [f"Missing plan file: {plan_path}"]

    text = plan_path.read_text(encoding="utf-8", errors="replace")
    headings = [line for line in text.splitlines() if line.lstrip().startswith("#")]
    errors: List[str] = []
    for piece in pieces:
        pid = piece.get("id", "")
        if not pid:
            continue
        pattern = re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(pid)}(?![A-Za-z0-9_-])")
        if not any(pattern.search(h) for h in headings):
            errors.append(f"Piece '{pid}' has no matching markdown heading in docs/NIGHT_SHIFT_PLAN.md.")
    return errors


def _run_cmd(workspace: Path, cmd: List[str], timeout_s: int = 10) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        return proc.returncode, (proc.stdout or proc.stderr).strip()
    except Exception as exc:
        return 1, str(exc)


def run_preflight(workspace: Path) -> Dict[str, Any]:
    """Run deterministic Night Shift isolation, git, quota, and plan readiness checks."""
    errors: List[str] = []
    warnings: List[str] = []
    checks: Dict[str, Any] = {}

    rc_git, out_git = _run_cmd(workspace, ["git", "rev-parse", "--is-inside-work-tree"])
    is_git = rc_git == 0 and out_git == "true"
    checks["is_git_repo"] = is_git
    if not is_git:
        errors.append("Workspace is not a git repository. Initialize git before starting Night Shift.")
    else:
        rc_br, branch = _run_cmd(workspace, ["git", "rev-parse", "--abbrev-ref", "HEAD"])
        checks["branch"] = branch if rc_br == 0 else None
        if branch in ("main", "master"):
            warnings.append(f"Currently on '{branch}'. Create/switch to `night-shift/<slug>` before coding.")

        rc_st, status_out = _run_cmd(workspace, ["git", "status", "--porcelain"])
        clean = rc_st == 0 and not status_out
        checks["git_clean"] = clean
        if not clean:
            warnings.append("Working tree has uncommitted changes.")

    gi_path = workspace / ".gitignore"
    gi_text = gi_path.read_text(encoding="utf-8") if gi_path.exists() else ""
    missing_gi = [entry for entry in (".night-shift/", ".DS_Store", ".venture-studio/") if entry not in gi_text]
    checks["gitignore_missing"] = missing_gi
    if missing_gi:
        warnings.append(f".gitignore is missing: {', '.join(missing_gi)}")

    rc_agy, out_agy = _run_cmd(workspace, ["agy", "usage", "--json"], timeout_s=8)
    agy_ok = False
    if rc_agy == 0 and out_agy:
        try:
            json.loads(out_agy)
            agy_ok = True
        except Exception:
            agy_ok = False
    checks["agy_usage_ok"] = agy_ok
    if not agy_ok:
        warnings.append("`agy usage --json` unavailable; live quota checks will be skipped.")

    state_path = workspace / ".night-shift" / "state.json"
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            pieces = state.get("pieces", [])
            dag_errs = validate_dag(pieces)
            plan_errs = validate_plan_alignment(workspace, pieces)
            checks["dag_errors"] = dag_errs
            checks["plan_alignment_errors"] = plan_errs
            errors.extend(dag_errs)
            warnings.extend(plan_errs)
        except Exception as exc:
            errors.append(f"Failed to parse .night-shift/state.json: {exc}")
    else:
        checks["state_exists"] = False

    return {
        "ok": len(errors) == 0,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
    }
