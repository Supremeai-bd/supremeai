#!/usr/bin/env python3
"""Task 9 Phase 5 (issue #1872) — bisect/revert lesson feed → ingest_pr_knowledge।

`nightly_bisect` (PR #1866) এর রিপোর্ট থেকে, অথবা revert ইভেন্ট থেকে, গঠিত
লেসনকে pr-knowledge-envelope v2 (role: ci-fixer) হিসেবে
`scripts/ci/ingest_pr_knowledge.py`-এ পাঠায় — Supabase + AI-exchange-এর
সঞ্চয় ও বিনিময় ওই ইঞ্জিনেই (এই স্ক্রিপ্ট শুধু লেসন গঠন ও ট্রিগার)।

নকশা-সীমা (মালিকের নিয়ম):
  - `knowledge-share/` জাতীয় নতুন ডিরেক্টরি/টপিক-ডক নয় (AGENTS.md হার্ড রুল)।
  - Supabase ক্রেড না থাকলে সৎভাবে --dry-run-এ নেমে পড়ে (never fake success)।
  - role: ci-fixer-এর বাধ্যতামূলক ফিল্ড: root_cause_analysis,
    cross_platform_guarantee, fast_path_quota_impact।

ব্যবহার:
  python scripts/ci/bisect_lesson_feed.py --report /tmp/bisect-report.json
  python scripts/ci/bisect_lesson_feed.py --mode revert --pr-num 123 --title 'Revert "..."'
  python scripts/ci/bisect_lesson_feed.py --self-test
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404 - static list-argv tool invocation only
import sys
import tempfile
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MARKER_OPEN = "<!-- pr-knowledge-envelope v2 -->"
_MARKER_CLOSE = "<!-- /pr-knowledge-envelope -->"

# ci-fixer role-এর বাধ্যতামূলক ফিল্ড (ingest_pr_knowledge.ROLE_REQUIRED_FIELDS এর
# সাথে সামঞ্জস্য — self-test দুই পাশেই যাচাই করে)।
CI_FIXER_REQUIRED = ("root_cause_analysis", "cross_platform_guarantee", "fast_path_quota_impact")

_DEFAULT_CROSS_PLATFORM = (
    "bounded bisect/rerun pinned to committed lockfiles on the nightly ubuntu lane; "
    "windows local-tier covered by the same pr-battery args"
)
_DEFAULT_QUOTA_IMPACT = (
    "nightly full-suite lane only — no PR fast-path quota consumed (rank-1-only full CI unchanged)"
)


def build_lesson_envelope(report: dict, mode: str = "bisect") -> dict:
    """bisect/revert রিপোর্ট থেকে ci-fixer v2 envelope (dict) গঠন করে।"""
    if mode == "revert":
        reverted = report.get("reverted_pr", "?")
        reason = str(
            report.get("root_cause") or report.get("reason") or "upstream change regressed main"
        )
        root_cause = f"Revert of PR {reverted}: {reason}"
    else:
        suspect = report.get("suspect_commit") or report.get("bad_commit") or "unknown"
        failing = report.get("failing_tests") or []
        if isinstance(failing, str):
            failing = [failing]
        root_cause = str(
            report.get("root_cause")
            or f"nightly_bisect pinned suspect commit {suspect}; failing: {', '.join(map(str, failing[:10])) or 'n/a'}"
        )
    knowledge = {
        "root_cause_analysis": root_cause,
        "cross_platform_guarantee": str(
            report.get("cross_platform_guarantee") or _DEFAULT_CROSS_PLATFORM
        ),
        "fast_path_quota_impact": str(report.get("fast_path_quota_impact") or _DEFAULT_QUOTA_IMPACT),
    }
    return {"role": "ci-fixer", "knowledge": knowledge, "source": f"bisect_lesson_feed:{mode}"}


def render_body(envelope: dict) -> str:
    return f"{_MARKER_OPEN}\n{json.dumps(envelope, ensure_ascii=False, indent=2)}\n{_MARKER_CLOSE}\n"


def supabase_creds_present() -> bool:
    return bool(os.environ.get("SUPABASE_URL") and (
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ.get("SUPABASE_ANON_KEY")
    ))


def feed_lesson(body: str, *, pr_num: int, title: str, dry_run: bool) -> int:
    """envelope body লেখে + ingest_pr_knowledge CLI চালায় (সঞ্চয় সেখানেই)।"""
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
        fh.write(body)
        body_path = fh.name
    cmd = [
        sys.executable,
        str(_REPO_ROOT / "scripts" / "ci" / "ingest_pr_knowledge.py"),
        "--body-file",
        body_path,
        "--title",
        title,
        "--pr-num",
        str(pr_num),
    ]
    if dry_run or not supabase_creds_present():
        cmd.append("--dry-run")
        if not dry_run:
            print("Supabase creds absent — ingesting in --dry-run (honest degradation).")
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=120, check=False
        )  # nosec B603
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        return proc.returncode
    finally:
        try:
            os.unlink(body_path)
        except OSError:
            pass

def _expect(condition: object, message: str = "self-test check failed") -> None:
    """`assert`-এর বিকল্প: `python -O` assert মুছে দেয়, ফলে self-test ফাঁকা-পাস করত (bandit B101)।"""
    if not condition:
        raise AssertionError(message)


def self_test() -> int:
    """হার্মেটিক চুক্তি-পরীক্ষা — কোনো নেটওয়ার্ক/DB নেই।"""
    sample = {"suspect_commit": "abc123", "failing_tests": ["tests/test_x.py::test_y"]}
    envelope = build_lesson_envelope(sample, mode="bisect")
    _expect(envelope["role"] == "ci-fixer", "role must be ci-fixer")
    for field in CI_FIXER_REQUIRED:
        _expect(envelope["knowledge"].get(field), f"missing required field {field}")
    body = render_body(envelope)
    _expect(_MARKER_OPEN in body and _MARKER_CLOSE in body, "v2 markers required")
    parsed = json.loads(body.split(_MARKER_OPEN)[1].split(_MARKER_CLOSE)[0])
    _expect(parsed == envelope, "marker round-trip must preserve envelope")
    revert_env = build_lesson_envelope({"reverted_pr": 42, "reason": "regression"}, mode="revert")
    _expect(revert_env["role"] == "ci-fixer")
    _expect("42" in revert_env["knowledge"]["root_cause_analysis"])

    # ingest_pr_knowledge-এর সাথে ফিল্ড-চুক্তির সামঞ্জস্য (import-মাত্র, নেটওয়ার্ক নেই)
    sys.path.insert(0, str(_REPO_ROOT))
    try:
        from scripts.ci.ingest_pr_knowledge import ROLE_REQUIRED_FIELDS

        _expect(set(CI_FIXER_REQUIRED) == set(ROLE_REQUIRED_FIELDS["ci-fixer"]), (
            "CI_FIXER_REQUIRED drifted from ingest_pr_knowledge.ROLE_REQUIRED_FIELDS"
        ))
    except ImportError:
        print("note: ingest_pr_knowledge not importable here — field parity check skipped")

    print("bisect_lesson_feed self-test: OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="bisect/revert lesson feed → ingest_pr_knowledge")
    parser.add_argument("--mode", choices=["bisect", "revert"], default="bisect")
    parser.add_argument("--report", default="", help="bisect/report JSON path")
    parser.add_argument("--pr-num", type=int, default=0)
    parser.add_argument("--title", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    report: dict = {}
    if args.report:
        report_path = Path(args.report)
        if not report_path.is_file():
            print(f"report not found: {report_path} — nothing to feed (honest no-op).")
            return 0
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            print(f"::error::bisect report unreadable ({type(exc).__name__}) — nothing stored.")
            return 1
    elif args.mode == "bisect":
        print("no --report given and mode=bisect — nothing to feed (honest no-op).")
        return 0

    envelope = build_lesson_envelope(report, mode=args.mode)
    title = args.title or f"lesson:{args.mode}:{args.pr_num}"
    return feed_lesson(render_body(envelope), pr_num=args.pr_num, title=title, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
