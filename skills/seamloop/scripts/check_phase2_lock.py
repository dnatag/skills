#!/usr/bin/env python3
"""Fail if any locked contract, integration test, or linter file was modified.

Usage:
    python3 check_phase2_lock.py [--lock GLOB ...]
"""

import argparse
from fnmatch import fnmatch
import subprocess
import sys

DEFAULT_LOCKED_PATTERNS = [
    "**/ports.rs",
    "ports.rs",
    "**/ports.go",
    "ports.go",
    "**/*_integration.rs",
    "*_integration.rs",
    "**/*_integration_test.go",
    "*_integration_test.go",
    "**/clippy.toml",
    "clippy.toml",
    "**/.golangci.yml",
    ".golangci.yml",
    "**/cassettes/**",
    "cassettes/**",
]


def changed_files() -> list[str]:
    """Return staged, unstaged, and untracked modified file paths."""
    cmds = [
        ["git", "diff", "--name-only"],
        ["git", "diff", "--cached", "--name-only"],
    ]
    paths: set[str] = set()
    for cmd in cmds:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            print(f"[seamloop] git error: {proc.stderr.strip()}", file=sys.stderr)
            sys.exit(2)
        for line in proc.stdout.splitlines():
            line = line.strip()
            if line:
                paths.add(line)
    return sorted(paths)


def matches_any(path: str, patterns: list[str]) -> bool:
    return any(fnmatch(path, pat) for pat in patterns)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Phase 2 read-only file locks.")
    parser.add_argument(
        "--lock",
        action="append",
        default=[],
        help="Additional glob pattern to lock (may be repeated).",
    )
    args = parser.parse_args()

    patterns = DEFAULT_LOCKED_PATTERNS + args.lock
    violations = [p for p in changed_files() if matches_any(p, patterns)]

    if violations:
        print("[seamloop] PHASE 2 LOCK VIOLATION — locked contract/test files modified:")
        for v in violations:
            print(f"  - {v}")
        print(
            "\nRevert these files or STOP and emit a Seam Escalation to the human."
        )
        return 1

    print("[seamloop] Phase 2 lock check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
