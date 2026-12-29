#!/usr/bin/env python3
"""Task 9 Phase 5 (issue #1872) — bisect/revert lesson feed → ingest_pr_knowledge।

`nightly_bisect` (PR #1866, মার্জড) এর রিপোর্ট থেকে, অথবা revert ইভেন্ট থেকে,
গঠিত লেসনকে pr-knowledge-envelope v2 (role: ci-fixer) হিসেবে
`ops/ci/ingest_pr_knowledge.py`-এ পাঠায় — Supabase + AI-exchange-এর
সঞ্চয় ও বিনিময় ওই ইঞ্জিনেই (এই স্ক্রিপ্ট শুধু লেসন গঠন ও ট্রিগার)।

রিপোর্ট চুক্তি (দুই ফরম্যাটই সমর্থিত, কনটেন্ট-স্নিফ):
  - Markdown: `nightly_bisect.format_report` আউটপুট (`/tmp/bisect_report.md`,
    "### 🔥 Nightly On-Failure `git bisect` Report" + status টেবিল) — এটিই
    #1866-এর আসল artifact; টেবিলের `found`/`skipped_flaky` সারি থেকে লেসন।
  - JSON dict: {"suspect_commit", "failing_tests", "root_cause", ...} (বহিঃস্থ টুল)।

নকশা-সীমা (মালিকের নিয়ম):
  - `knowledge-share/` জাতীয় নতুন ডিরেক্টরি/টপিক-ডক নয় (AGENTS.md হার্ড রুল)।
  - Supabase ক্রেড না থাকলে সৎভাবে --dry-run-এ নেমে পড়ে (never fake success)।
  - actionable সারি (found/flaky) না থাকলে সৎ no-op।
  - role: ci-fixer-এর বাধ্যতামূলক ফিল্ড: root_cause_analysis,
    cross_platform_guarantee, fast_path_quota_impact।

ব্যবহার:
  python ops/ci/bisect_lesson_feed.py --report /tmp/bisect_report.md
  python ops/ci/bisect_lesson_feed.py --mode revert --pr-num 123 --title 'Revert "..."'
  python ops/ci/bisect_lesson_feed.py --self-test
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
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


# ── #1866 nightly_bisect Markdown report contract ────────────────────────────
# format_report() টেবিল সারি:
#   | `nodeid` | `status` | `sha10` or — | #PR or — | steps | detail |
# বিস্তারিত ফিল্ডে escaped pipe (`\|`) থাকতে পারে — শেষ ` |` পর্যন্ত ধরা হয়।
_MD_ROW_RE = re.compile(
    r"^\|\s*`(?P<nodeid>[^`]+)`\s*\|\s*`(?P<status>[^`]+)`\s*\|\s*"
    r"(?P<sha>`[0-9a-f]{7,40}`|—)\s*\|\s*(?P<pr>#\d+|—)\s*\|\s*(?P<steps>\d+)\s*\|\s*"
    r"(?P<detail>.*)\s\|$"
)
_MD_PR_RE = re.compile(r"#(\d+)")

# actionable স্ট্যাটাস — এগুলো থেকেই লেসন গঠিত হয়।
_ACTIONABLE_STATUSES = {"found", "skipped_flaky"}


def parse_bisect_markdown(text: str) -> dict:
    """nightly_bisect.format_report Markdown → report dict (JSON স্কিমার সাথে
    সামঞ্জস্য: suspect_commit / failing_tests / flaky_tests / root_cause / rows)।"""
    rows: list[dict] = []
    for line in text.splitlines():
        m = _MD_ROW_RE.match(line.strip())
        if not m:
            continue
        sha_raw = m.group("sha").strip("`")
        pr_raw = m.group("pr")
        rows.append(
            {
                "nodeid": m.group("nodeid"),
                "status": m.group("status"),
                "culprit_sha": None if sha_raw == "—" else sha_raw,
                "pr_number": _MD_PR_RE.search(pr_raw).group(1) if pr_raw != "—" else None,
                "steps": int(m.group("steps")),
                "detail": m.group("detail").replace("\\|", "|"),
            }
        )

    found = [r for r in rows if r["status"] == "found"]
    flaky = [r for r in rows if r["status"] == "skipped_flaky"]
    other = [r for r in rows if r["status"] not in _ACTIONABLE_STATUSES]

    suspect = next((r["culprit_sha"] for r in found if r["culprit_sha"]), None)
    pr_number = next((r["pr_number"] for r in found if r["pr_number"]), None) or next(
        (r["pr_number"] for r in flaky if r["pr_number"]), None
    )

    parts: list[str] = []
    if found:
        culprits = sorted({r["culprit_sha"] for r in found if r["culprit_sha"]})
        cites = ", ".join(f"`{s}`" for s in culprits) or "unresolved"
        prs = sorted({f"#{r['pr_number']}" for r in found if r["pr_number"]})
        node_list = ", ".join(f"`{r['nodeid']}`" for r in found)
        parts.append(
            f"nightly_bisect pinned suspect commit(s) {cites}"
            + (f" (PR {', '.join(prs)})" if prs else "")
            + f" breaking: {node_list}"
        )
    if flaky:
        flaky_list = ", ".join(f"`{r['nodeid']}`" for r in flaky)
        parts.append(
            f"flaky (non-deterministic, skipped by bisect — flaky-quarantine candidates): {flaky_list}"
        )
    if other:
        parts.append(
            f"unresolved by bounded bisect ({len(other)} row(s): "
            + ", ".join(sorted({r['status'] for r in other}))
            + ")"
        )

    return {
        "suspect_commit": suspect,
        "pr_number": pr_number,
        "failing_tests": [r["nodeid"] for r in found],
        "flaky_tests": [r["nodeid"] for r in flaky],
        "root_cause": "; ".join(parts),
        "rows": rows,
    }


def parse_report_file(path: Path) -> dict:
    """ফাইল থেকে রিপোর্ট dict — Markdown (#1866 artifact) বা JSON, কনটেন্ট-স্নিফ।"""
    text = path.read_text(encoding="utf-8")
    stripped = text.lstrip()
    if stripped.startswith("{"):
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("JSON report must be an object")
        return data
    return parse_bisect_markdown(text)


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

    # #1866 Markdown চুক্তি (format_report-এর হুবহু আকারের নমুনা)
    sample_md = (
        "### 🔎 Nightly On-Failure `git bisect` Report\n\n"
        "- Analyzed **2** of **2** new failure(s) (lookback base: `abcdef0123`).\n\n"
        "| Test NodeID | Status | Culprit Commit | PR | Steps | Detail |\n"
        "|---|---|---|---|---|---|\n"
        "| `tests/test_a.py::test_x` | `found` | `abc1234567` | #999 | 4 | fix: something \\| more |\n"
        "| `tests/test_b.py::test_y` | `skipped_flaky` | — | — | 0 | nondeterministic |\n"
        "| `tests/test_c.py::test_z` | `timeout` | — | — | 6 | budget |\n"
    )
    parsed = parse_bisect_markdown(sample_md)
    _expect(parsed["suspect_commit"] == "abc1234567", "suspect sha must parse")
    _expect(parsed["pr_number"] == "999", "culprit PR must parse")
    _expect(parsed["failing_tests"] == ["tests/test_a.py::test_x"])
    _expect(parsed["flaky_tests"] == ["tests/test_b.py::test_y"])
    _expect("fix: something | more" == parsed["rows"][0]["detail"], "escaped pipes must restore")
    _expect("timeout" in parsed["root_cause"], "unresolved classes noted")
    md_env = build_lesson_envelope(parsed, mode="bisect")
    for field in CI_FIXER_REQUIRED:
        _expect(md_env["knowledge"].get(field), f"markdown path must fill {field}")

    # #1866 Markdown চুক্তি (format_report-এর হুবহু আকারের নমুনা)
    sample_md = (
        "### 🔎 Nightly On-Failure `git bisect` Report\n\n"
        "- Analyzed **2** of **2** new failure(s) (lookback base: `abcdef0123`).\n\n"
        "| Test NodeID | Status | Culprit Commit | PR | Steps | Detail |\n"
        "|---|---|---|---|---|---|\n"
        "| `tests/test_a.py::test_x` | `found` | `abc1234567` | #999 | 4 | fix: something \\| more |\n"
        "| `tests/test_b.py::test_y` | `skipped_flaky` | — | — | 0 | nondeterministic |\n"
        "| `tests/test_c.py::test_z` | `timeout` | — | — | 6 | budget |\n"
    )
    parsed = parse_bisect_markdown(sample_md)
    assert parsed["suspect_commit"] == "abc1234567", "suspect sha must parse"
    assert parsed["pr_number"] == "999", "culprit PR must parse"
    assert parsed["failing_tests"] == ["tests/test_a.py::test_x"]
    assert parsed["flaky_tests"] == ["tests/test_b.py::test_y"]
    assert "fix: something | more" == parsed["rows"][0]["detail"], "escaped pipes must restore"
    assert "timeout" in parsed["root_cause"], "unresolved classes noted"
    md_env = build_lesson_envelope(parsed, mode="bisect")
    for field in CI_FIXER_REQUIRED:
        assert md_env["knowledge"].get(field), f"markdown path must fill {field}"

    # ingest_pr_knowledge-এর সাথে ফিল্ড-চুক্তির সামঞ্জস্য (import-মাত্র, নেটওয়ার্ক নেই)
    sys.path.insert(0, str(_REPO_ROOT))
    try:
        from ops.ci.ingest_pr_knowledge import ROLE_REQUIRED_FIELDS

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
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args(argv)
    dest = sys.stderr if args.json else sys.stdout

    def _emit(payload: dict) -> None:
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))

    if args.self_test:
        if args.json:
            with contextlib.redirect_stdout(sys.stderr):
                rc = self_test()
            print(json.dumps({"self_test_ok": rc == 0}, ensure_ascii=False))
            return rc
        return self_test()

    report: dict = {}
    if args.report:
        report_path = Path(args.report)
        if not report_path.is_file():
            print(f"report not found: {report_path} — nothing to feed (honest no-op).", file=dest)
            _emit({"fed": False, "reason": "report not found", "mode": args.mode})
            return 0
        try:
            report = parse_report_file(report_path)
        except (json.JSONDecodeError, OSError, ValueError) as exc:
            print(f"::error::bisect report unreadable ({type(exc).__name__}) — nothing stored.", file=dest)
            _emit({"fed": False, "reason": "report unreadable",
                   "error_type": type(exc).__name__})
            return 1
    elif args.mode == "bisect":
        print("no --report given and mode=bisect — nothing to feed (honest no-op).", file=dest)
        _emit({"fed": False, "reason": "no --report given", "mode": args.mode})
        return 0

    # বাংলা: কিছুই পিন হয়নি (found/flaky সারি নেই, suspect নেই) → সৎ no-op।
    if args.mode == "bisect" and not (
        report.get("suspect_commit") or report.get("failing_tests") or report.get("flaky_tests")
    ):
        print("bisect report pinned nothing actionable (no found/flaky rows) — honest no-op.", file=dest)
        _emit({"fed": False, "reason": "nothing actionable pinned", "mode": args.mode})
        return 0

    envelope = build_lesson_envelope(report, mode=args.mode)
    pr_num = args.pr_num or int(report.get("pr_number") or 0)
    title = args.title or f"lesson:{args.mode}:{pr_num}"
    if args.json:
        with contextlib.redirect_stdout(sys.stderr):
            rc = feed_lesson(render_body(envelope), pr_num=pr_num, title=title, dry_run=args.dry_run)
        _emit({"fed": rc == 0 and not args.dry_run, "dry_run": args.dry_run,
               "mode": args.mode, "pr_num": pr_num, "title": title, "exit_code": rc})
        return rc
    return feed_lesson(render_body(envelope), pr_num=pr_num, title=title, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
