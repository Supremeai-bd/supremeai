#!/usr/bin/env python3
"""Task 9 Phase 6 (issue #1872) — ADVISORY fast-preflight (পরীক্ষামূলক)।

গ্রাফ-নির্বাচিত টেস্ট আগে (≤৩০ সেকেন্ড budget) চলে দ্রুত সংকেত দেয় —
কিন্তু পূর্ণ ব্যাটারি অপরিবর্তিত কর্তৃপক্ষ (এটি কখনো টেস্ট-স্কিপ নয়)।
"৭০%+ সাশ্রয়" দাবিটি আগে মাপতে হবে: প্রতিটি রান measurement JSON লেখে
(selected tests, wall time, budget) — সিদ্ধান্ত পরে সেই ডেটা দিয়েই।

নির্বাচন (সরল, সৎ, পুনর্ব্যবহারযোগ্য):
  1. পরিবর্তিত non-test .py → সমতুল্য test tree (core/** → core/tests/**,
     gateway/** → gateway/tests/**, tests/** → tests/**, অন্যান্য → tests/**)।
  2. extra: যে test ফাইলগুলো পরিবর্তিত মডিউলের নাম import/refer করে
     (বাউন্ডেড স্ক্যান, সর্বোচ্চ ৪০০ টেস্ট ফাইল)।

সবসময় exit 0 (advisory) — শুধু টুল-নিজের infra ভাঙলে exit 2 (fail-closed)।
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess  # nosec B404 - static list-argv tool invocation only
import sys
import time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BUDGET_S = 30
MAX_TEST_FILES_SCANNED = 400

# বাংলা মন্তব্য (#2631): মৃত core/|gateway/ প্রিফিক্স → লাইভ apps/ প্রিফিক্স (fallback ছাড়াই সঠিক ডোমেইন-ম্যাপ)।
_DOMAIN_TREES = (
    ("apps/core/", ("apps/core/tests",)),
    ("apps/gateway/", ("apps/gateway/tests",)),
    ("tests/", ("tests",)),
)
_FALLBACK_TREES = ("tests", "apps/core/tests", "apps/gateway/tests")


def select_impacted_tests(changed: set[str], repo_root: Path = _REPO_ROOT) -> list[str]:
    """পরিবর্তিত ফাইল → সম্ভাব্য প্রভাবিত টেস্ট ফাইল (sorted, de-duped)।"""
    test_roots: set[str] = set()
    changed_modules: set[str] = set()
    for path in changed:
        if not path.endswith(".py") or "/tests/" in path or path.startswith("tests/"):
            continue
        module = Path(path).stem
        if module != "__init__":
            changed_modules.add(module)
        matched = False
        for prefix, trees in _DOMAIN_TREES:
            if path.startswith(prefix):
                test_roots.update(trees)
                matched = True
        if not matched:
            test_roots.update(_FALLBACK_TREES)

    selected: set[str] = set()
    scanned = 0
    for root in sorted(test_roots):
        base = repo_root / root
        if not base.is_dir():
            continue
        for f in sorted(base.rglob("test_*.py")):
            scanned += 1
            if scanned > MAX_TEST_FILES_SCANNED:
                break
            rel = f.relative_to(repo_root).as_posix()
            if changed_modules:
                try:
                    text = f.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if any(re.search(rf"\b{re.escape(m)}\b", text) for m in changed_modules):
                    selected.add(rel)
            else:
                selected.add(rel)
    return sorted(selected)


def _git(*argv: str) -> bool:
    try:
        return subprocess.run(  # nosec B603 B607 - static git invocation
            ["git", *argv], capture_output=True, text=True, timeout=60, check=False, cwd=_REPO_ROOT,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _ensure_ref(ref: str) -> bool:
    """বাংলা: ref না থাকলে shallow clone একধাপ গভীর করে আবার দেখে (actions/checkout depth 1)।"""
    probe = ("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if _git(*probe):
        return True
    return _git("fetch", "--deepen=1", "--no-tags", "--quiet", "origin") and _git(*probe)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="advisory fast-preflight (Phase 6, experimental)")
    parser.add_argument("--changed-since", default="HEAD")
    parser.add_argument("--budget", type=int, default=DEFAULT_BUDGET_S)
    parser.add_argument("--write-report", default="")
    parser.add_argument("--pytest-cmd", default=f"{sys.executable} -m pytest")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON report (agent contract)")
    args = parser.parse_args(argv)
    dest = sys.stderr if args.json else sys.stdout

    if not _ensure_ref(args.changed_since):
        # বাংলা: shallow checkout-এ (nightly, depth 1) `HEAD~1` নেই — advisory ধাপ, তাই error নয়, সৎ notice।
        print(f"::notice::{args.changed_since} is not in this (shallow) checkout — advisory preflight skipped.", file=dest)
        if args.json:
            print(json.dumps({"phase": "6-advisory-fast-preflight",
                              "changed_since": args.changed_since, "outcome": "skipped",
                              "reason": "changed_since ref not in this checkout",
                              "changed_count": 0, "selected_tests": [], "selected_count": 0},
                             ensure_ascii=False, indent=2))
        return 0
    try:
        diff = subprocess.run(  # nosec B603 B607 - static git invocation
            ["git", "diff", "--name-only", "--diff-filter=ACMR", args.changed_since],
            capture_output=True, text=True, timeout=30, check=True, cwd=_REPO_ROOT,
        )
    except Exception as exc:
        print(f"::error::git diff failed ({type(exc).__name__}) — preflight cannot select.", file=dest)
        if args.json:
            print(json.dumps({"phase": "6-advisory-fast-preflight",
                              "changed_since": args.changed_since, "outcome": "error",
                              "error_type": type(exc).__name__}, ensure_ascii=False, indent=2))
        return 2

    changed = {ln.strip() for ln in diff.stdout.splitlines() if ln.strip()}
    tests = select_impacted_tests(changed)
    started = time.time()
    outcome = "no-tests-selected"
    if tests:
        cmd = [*args.pytest_cmd.split(), *tests, "-q", "--timeout=20", "-p", "no:cacheprovider"]
        try:
            proc = subprocess.run(  # nosec B603 - list-argv pytest
                cmd, capture_output=True, text=True, timeout=args.budget, cwd=_REPO_ROOT,
                check=False,
            )
            outcome = "pass" if proc.returncode == 0 else "fail"
        except subprocess.TimeoutExpired:
            outcome = "budget-exceeded"
    elapsed = time.time() - started

    report = {
        "phase": "6-advisory-fast-preflight",
        "changed_since": args.changed_since,
        "changed_count": len(changed),
        "selected_tests": tests,
        "selected_count": len(tests),
        "outcome": outcome,
        "wall_time_s": round(elapsed, 2),
        "budget_s": args.budget,
        "note": "advisory only — full battery remains authoritative; savings must be measured before any skip decision",
    }
    if args.write_report:
        Path(args.write_report).write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(
        f"advisory preflight: {len(tests)} test file(s) selected, outcome={outcome}, "
        f"wall={elapsed:.1f}s (budget {args.budget}s) — advisory, full battery runs regardless",
        file=dest,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
