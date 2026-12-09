#!/usr/bin/env python3
"""Fast, token-efficient Python project search helper for Night Shift agents.

Searches file paths, symbol definitions, and content matches while skipping
lockfiles, build artifacts, and dependency directories.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List


SKIP_DIRS = {
    ".git",
    ".night-shift",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".next",
    ".turbo",
    "coverage",
    ".pytest_cache",
}

SKIP_FILES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "Cargo.lock",
    "poetry.lock",
}

SYMBOL_RE = re.compile(
    r"^\s*(?:async\s+)?(?:def|class|function|const|let|var|export\s+(?:async\s+)?(?:function|class|const|interface|type))\s+([A-Za-z0-9_]+)"
)


def search_repo(
    workspace: Path,
    terms: List[str],
    max_files: int = 12,
    max_matches_per_file: int = 5,
) -> Dict[str, Any]:
    normalized = [t.lower() for t in terms if t.strip()]
    if not normalized:
        return {"query": terms, "results": []}

    ranked: List[Dict[str, Any]] = []

    for root, dirs, files in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for fname in files:
            if fname in SKIP_FILES or fname.startswith("."):
                continue
            fpath = Path(root) / fname
            rel = str(fpath.relative_to(workspace))

            # Skip binary or huge files (>256 KB)
            try:
                if fpath.stat().st_size > 262144:
                    continue
                text = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue

            lines = text.splitlines()
            score = 0
            rel_lower = rel.lower()
            for term in normalized:
                if term in rel_lower:
                    score += 5

            matches: List[Dict[str, Any]] = []
            for idx, line in enumerate(lines, start=1):
                line_lower = line.lower()
                hits = sum(1 for term in normalized if term in line_lower)
                if hits > 0:
                    is_symbol = bool(SYMBOL_RE.match(line))
                    score += hits * (3 if is_symbol else 1)
                    if len(matches) < max_matches_per_file:
                        matches.append(
                            {
                                "line": idx,
                                "symbol": is_symbol,
                                "snippet": line.strip()[:140],
                            }
                        )

            if score > 0:
                ranked.append(
                    {
                        "file": rel,
                        "lines": len(lines),
                        "score": score,
                        "matches": matches,
                    }
                )

    ranked.sort(key=lambda r: (-r["score"], r["lines"], r["file"]))
    return {
        "query": terms,
        "total_matching_files": len(ranked),
        "results": ranked[:max_files],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Search repo for relevant files and symbols")
    parser.add_argument("--workspace", default=".", help="Workspace root")
    parser.add_argument("--max-files", type=int, default=12)
    parser.add_argument("terms", nargs="+", help="Search keywords or symbol names")
    args = parser.parse_args()

    res = search_repo(Path(args.workspace).resolve(), args.terms, max_files=args.max_files)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
