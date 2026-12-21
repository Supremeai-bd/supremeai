#!/usr/bin/env python3
"""9-Folder Canonical Root Allowlist Guard (#2567).

বাংলা মন্তব্য (#2567): রিপোজিটরির রুটে নতুন অযাচিত ফোল্ডার তৈরি (root sprawl)
স্থায়ীভাবে বন্ধ করে। কেবল ৯টি ক্যানোনিকাল ট্র্যাকড ফোল্ডার অনুমোদিত।
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

CANONICAL_ROOT_DIRS: frozenset[str] = frozenset(
    {
        "apps",
        "config",
        "data",
        "docs",
        "infra",
        "ops",
        "public-mirror",
        "skills",
        "tests",
    }
)


# #2567 restructure left a frozen legacy tail tracked on purpose: the
# twin policy sources + sidecar + legacy lock (exact-twin SSOT #2605;
# npm_dep_cve_guard LOCK_PATHS scans the legacy lock, #2059) plus
# LICENSE/AGENTS files. These two roots may only SHRINK (the guards that
# depend on their files fail-close if a file vanishes) — they never
# justify a new root dir, so they are exempt from the allowlist check
# but not from it existing.
# A5 (#2371, 2026-12-21): both roots shrunk to EMPTY — the 6 infra files
# (byte-identical policy/sidecar duplicates + legacy npm lock + LICENSEs)
# and the 2 vscode files (generated pointer + LICENSE) retired to their
# canonical homes; the set stays as the shrink-only ratchet mechanism.
LEGACY_ROOT_DIRS: frozenset[str] = frozenset()


def tracked_top_level_dirs(repo_root: Path) -> set[str]:
    out = subprocess.run(
        ["git", "ls-files"],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    dirs: set[str] = set()
    for rel in out.splitlines():
        if "/" not in rel:
            continue
        top = rel.split("/", 1)[0]
        if top.startswith("."):
            continue
        dirs.add(top)
    return dirs


def find_disallowed_root_dirs(repo_root: Path) -> list[str]:
    return sorted(
        tracked_top_level_dirs(repo_root) - CANONICAL_ROOT_DIRS - LEGACY_ROOT_DIRS
    )


def main() -> int:
    repo_root = Path(__file__).resolve().parents[2]
    bad = find_disallowed_root_dirs(repo_root)
    if bad:
        print(
            f"[root-layout-guard] FAIL: disallowed tracked root dir(s): {', '.join(bad)}\n"
            f"Allowed canonical root dirs (9): {', '.join(sorted(CANONICAL_ROOT_DIRS))}\n"
            f"Frozen legacy roots (shrink-only, exempt): {', '.join(sorted(LEGACY_ROOT_DIRS))}",
            file=sys.stderr,
        )
        return 1
    print(f"[root-layout-guard] PASS: {len(CANONICAL_ROOT_DIRS)} canonical root dirs verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
