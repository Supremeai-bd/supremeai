#!/usr/bin/env python3
"""Pre-commit secret-leak scanner (audit §7): staged diff-এ পরিচিত credential pattern।

Hook: .githooks/pre-commit (git config core.hooksPath .githooks)।
ব্যবহার: python3 ops/ci/precommit_secret_scan.py --staged
Match-এর মান কখনো print হয় না — শুধু ফাইল + pattern-এর নাম (CodeQL-safe)।
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from typing import Callable

PATTERNS: dict[str, re.Pattern[str]] = {
    "github_token": re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"),
    "aws_access_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "openai_style_key": re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    "generic_key_assignment": re.compile(r"(?i)\b(api[_-]?key|secret|token|password)\s*[:=]\s*['\"][^'\"]{8,}['\"]"),
}

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


def scan_text(path: str, text: str) -> list[tuple[str, str]]:
    return [(path, kind) for kind, pat in PATTERNS.items() if pat.search(text or "")]


def staged_diff(runner: Runner = subprocess.run) -> str:
    proc = runner(["git", "diff", "--cached", "--unified=0"], capture_output=True, text=True)
    return proc.stdout or ""


def main(argv: list[str] | None = None, runner: Runner = subprocess.run) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--staged", action="store_true", help="git staged diff স্ক্যান করো (default)")
    ap.add_argument("--stdin", action="store_true", help="stdin থেকে diff পড়ো")
    args = ap.parse_args(argv)
    if args.stdin:
        diff = sys.stdin.read()
    else:
        diff = staged_diff(runner)
    current = ""
    leaks: list[tuple[str, str]] = []
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:]
        elif line.startswith("+") and not line.startswith("+++"):
            leaks += scan_text(current or "<unknown>", line[1:])
    if leaks:
        for path, kind in leaks:
            print(f"LEAK? {path}: {kind} pattern — commit আটকানো হলো (মান লুকানো হলো)", file=sys.stderr)
        return 1
    print("precommit_secret_scan: staged diff পরিষ্কার")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
