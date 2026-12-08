#!/usr/bin/env python3
"""On-failure bounded `git bisect` helper for the nightly full-suite ratchet job.

# বাংলা মন্তব্য: Nightly `full-suite-ratchet` গেট লাল হলে (নতুন regression ধরা পড়লে)
# baseline-এর বাইরে নতুন fail হওয়া deterministic pytest nodeid-গুলোর ওপর bounded
# `git bisect` চালিয়ে ঠিক কোন commit/PR-এ bug-টি প্রথম ঢুকেছে তা বের করে।
# সবসময় non-blocking (default exit 0) এবং `finally:`-এ `git bisect reset` নিশ্চিত করে।
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_BASELINE = _REPO_ROOT / "config" / "ci" / "full-suite-baseline.json"
_PR_NUMBER_RE = re.compile(r"\(#(\d+)\)")
_FIRST_BAD_RE = re.compile(r"^([0-9a-f]{7,40}) is the first '?bad'? commit\s*$", re.MULTILINE)


@dataclass(frozen=True)
class BisectResult:
    """একটি failed pytest nodeid-এর bisect ফলাফল।"""

    nodeid: str
    status: str  # "found" | "skipped_flaky" | "skipped_already_red" | "timeout" | "cap_reached" | "error"
    culprit_sha: str | None = None
    culprit_subject: str | None = None
    culprit_author: str | None = None
    pr_number: str | None = None
    steps_run: int = 0
    detail: str = ""


def _load_known_red(path: Path) -> set[str]:
    """baseline বা current JSON থেকে `known_red` nodeid সেট লোড করে।"""
    if not path.is_file():
        return set()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("known_red"), list):
        return set()
    return {
        str(entry).strip()
        for entry in data["known_red"]
        if str(entry).strip() and not str(entry).strip().startswith("#")
    }


def find_new_failures(current_path: Path, baseline_path: Path) -> list[str]:
    """baseline-এর বাইরে নতুন fail হওয়া pytest nodeid-গুলো sorted তালিকা হিসেবে ফেরত দেয়।"""
    current = _load_known_red(current_path)
    baseline = _load_known_red(baseline_path)
    return sorted(nodeid for nodeid in (current - baseline) if ".py" in nodeid)


def extract_pr_number(subject: str) -> str | None:
    """commit subject থেকে `(#1234)` ফরম্যাটের PR নম্বর বের করে।"""
    m = _PR_NUMBER_RE.search(subject)
    return m.group(1) if m else None


def _run_git(args: list[str], cwd: Path, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _resolve_good_base(cwd: Path, lookback: int) -> str | None:
    """first-parent ইতিহাসে `lookback` ধাপ পেছনের commit SHA বের করে।"""
    proc = _run_git(["rev-list", "--first-parent", f"-n{lookback + 1}", "HEAD"], cwd=cwd)
    if proc.returncode != 0:
        return None
    commits = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if len(commits) < 2:
        return None
    return commits[-1]


def _run_test_cmd(nodeid: str, cwd: Path, test_cmd_template: list[str], timeout: int) -> int:
    """নির্দিষ্ট nodeid-এর জন্য pytest (বা কাস্টম কমান্ড) চালিয়ে exit code ফেরত দেয়।"""
    cmd = [part.replace("{nodeid}", nodeid) for part in test_cmd_template]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return proc.returncode
    except subprocess.TimeoutExpired:
        return 124


def _read_commit_meta(sha: str, cwd: Path) -> tuple[str, str]:
    """commit SHA থেকে (subject, author) ফেরত দেয়।"""
    proc = _run_git(["show", "-s", "--format=%s%n%an", sha], cwd=cwd)
    if proc.returncode != 0:
        return ("", "")
    lines = proc.stdout.splitlines()
    subject = lines[0].strip() if len(lines) >= 1 else ""
    author = lines[1].strip() if len(lines) >= 2 else ""
    return (subject, author)


def bisect_nodeid(
    nodeid: str,
    *,
    cwd: Path,
    good_ref: str,
    max_steps: int = 6,
    per_step_timeout: int = 60,
    deadline_monotonic: float | None = None,
    test_cmd_template: list[str] | None = None,
) -> BisectResult:
    """একটি failed nodeid-এর ওপর bounded `git bisect` চালিয়ে প্রথম bad commit বের করে।"""
    # বাংলা মন্তব্য: ডিফল্ট কমান্ড হলো single-nodeid deterministic pytest (cache ছাড়া)।
    template = test_cmd_template or [
        sys.executable,
        "-m",
        "pytest",
        "{nodeid}",
        "-o",
        "addopts=",
        "-q",
        "-p",
        "no:cacheprovider",
        f"--timeout={per_step_timeout}",
    ]

    def _remaining() -> int:
        if deadline_monotonic is None:
            return per_step_timeout
        rem = int(deadline_monotonic - time.monotonic())
        return max(0, min(per_step_timeout, rem))

    # ১) আগে নিশ্চিত করি HEAD-এ সত্যিই fail করছে (flaky guard)
    rem = _remaining()
    if rem <= 0:
        return BisectResult(nodeid=nodeid, status="timeout", detail="time budget exhausted before start")
    head_rc = _run_test_cmd(nodeid, cwd, template, timeout=rem)
    if head_rc == 0:
        return BisectResult(
            nodeid=nodeid,
            status="skipped_flaky",
            detail="passed on HEAD retry — likely flaky, skipped bisect",
        )

    # মূল ব্রাঞ্চ বা commit SHA সংরক্ষণ করি যাতে শেষে সবসময় আগের অবস্থায় ফেরা যায়
    sym = _run_git(["symbolic-ref", "--short", "HEAD"], cwd=cwd)
    orig_ref = sym.stdout.strip() if sym.returncode == 0 and sym.stdout.strip() else _run_git(
        ["rev-parse", "HEAD"], cwd=cwd
    ).stdout.strip()

    steps_run = 0
    try:
        # ২) good_ref-এ আগে যাচাই করি যে টেস্টটা পাস করে কিনা
        co_good = _run_git(["checkout", "--quiet", good_ref], cwd=cwd)
        if co_good.returncode != 0:
            return BisectResult(
                nodeid=nodeid,
                status="error",
                detail=f"checkout good_ref {good_ref[:10]} failed: {co_good.stderr.strip()}",
            )
        rem = _remaining()
        if rem <= 0:
            return BisectResult(nodeid=nodeid, status="timeout", detail="time budget exhausted at good_ref")
        good_rc = _run_test_cmd(nodeid, cwd, template, timeout=rem)
        if good_rc != 0:
            return BisectResult(
                nodeid=nodeid,
                status="skipped_already_red",
                detail=f"also fails at lookback base {good_ref[:10]} (rc={good_rc})",
            )

        # ৩) মূল ref-এ ফিরে আসল binary search: HEAD = bad, good_ref = good
        _run_git(["checkout", "--quiet", orig_ref], cwd=cwd)
        start2 = _run_git(["bisect", "start", "--first-parent", "HEAD", good_ref], cwd=cwd)
        if start2.returncode != 0:
            start2 = _run_git(["bisect", "start", "HEAD", good_ref], cwd=cwd)
        if start2.returncode != 0:
            return BisectResult(
                nodeid=nodeid,
                status="error",
                detail=f"git bisect start HEAD {good_ref[:10]} failed: {start2.stderr.strip()}",
            )

        last_stdout = start2.stdout
        while steps_run < max_steps:
            m = _FIRST_BAD_RE.search(last_stdout)
            if m:
                sha = m.group(1)
                subject, author = _read_commit_meta(sha, cwd)
                return BisectResult(
                    nodeid=nodeid,
                    status="found",
                    culprit_sha=sha,
                    culprit_subject=subject,
                    culprit_author=author,
                    pr_number=extract_pr_number(subject),
                    steps_run=steps_run,
                )

            rem = _remaining()
            if rem <= 0:
                return BisectResult(
                    nodeid=nodeid,
                    status="timeout",
                    steps_run=steps_run,
                    detail="time budget exhausted during bisect",
                )

            rc = _run_test_cmd(nodeid, cwd, template, timeout=rem)
            steps_run += 1
            verdict = "good" if rc == 0 else "bad"
            step_proc = _run_git(["bisect", verdict], cwd=cwd)
            last_stdout = step_proc.stdout + "\n" + step_proc.stderr
            if step_proc.returncode != 0:
                return BisectResult(
                    nodeid=nodeid,
                    status="error",
                    steps_run=steps_run,
                    detail=f"git bisect {verdict} failed: {step_proc.stderr.strip()}",
                )

        # শেষ step-এর পর culprit পাওয়া গেছে কিনা চেক
        m = _FIRST_BAD_RE.search(last_stdout)
        if m:
            sha = m.group(1)
            subject, author = _read_commit_meta(sha, cwd)
            return BisectResult(
                nodeid=nodeid,
                status="found",
                culprit_sha=sha,
                culprit_subject=subject,
                culprit_author=author,
                pr_number=extract_pr_number(subject),
                steps_run=steps_run,
            )

        return BisectResult(
            nodeid=nodeid,
            status="cap_reached",
            steps_run=steps_run,
            detail=f"reached max_steps={max_steps} without converging",
        )
    finally:
        # বাংলা মন্তব্য: যেকোনো অবস্থাতেই repo-কে মূল ব্রাঞ্চে ফিরিয়ে আনা বাধ্যতামূলক।
        _run_git(["bisect", "reset"], cwd=cwd)
        if orig_ref:
            _run_git(["checkout", "--quiet", orig_ref], cwd=cwd)


def format_report(results: list[BisectResult], *, total_new_failures: int, good_base: str | None) -> str:
    """GitHub Step Summary ও artifact-এর জন্য সংক্ষিপ্ত Markdown রিপোর্ট তৈরি করে।"""
    lines = ["### 🔎 Nightly On-Failure `git bisect` Report", ""]
    if not results:
        lines.append(
            f"- No eligible new deterministic failures to bisect (new_failures={total_new_failures}, "
            f"good_base={good_base[:10] if good_base else 'unavailable'})."
        )
        return "\n".join(lines) + "\n"

    lines.append(
        f"- Analyzed **{len(results)}** of **{total_new_failures}** new failure(s) "
        f"(lookback base: `{good_base[:10] if good_base else 'unknown'}`)."
    )
    lines.append("")
    lines.append("| Test NodeID | Status | Culprit Commit | PR | Steps | Detail |")
    lines.append("|---|---|---|---|---|---|")
    for r in results:
        sha_cell = f"`{r.culprit_sha[:10]}`" if r.culprit_sha else "—"
        pr_cell = f"#{r.pr_number}" if r.pr_number else "—"
        detail = r.culprit_subject or r.detail or "—"
        detail = detail.replace("|", "\\|")
        lines.append(
            f"| `{r.nodeid}` | `{r.status}` | {sha_cell} | {pr_cell} | {r.steps_run} | {detail} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Nightly on-failure bounded git bisect culprit finder."
    )
    parser.add_argument("--current", required=True, help="Path to full-suite-current.json")
    parser.add_argument(
        "--baseline",
        default=str(_DEFAULT_BASELINE),
        help="Path to full-suite-baseline.json",
    )
    parser.add_argument("--lookback", type=int, default=30, help="First-parent commits to look back")
    parser.add_argument("--max-tests", type=int, default=3, help="Max failed tests to bisect")
    parser.add_argument("--max-steps", type=int, default=6, help="Max bisect steps per test")
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=300,
        help="Total wall-clock budget in seconds across all bisects",
    )
    parser.add_argument("--report", default=None, help="Optional path to write Markdown report")
    parser.add_argument("--repo-root", default=str(_REPO_ROOT), help="Git repository root")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root).resolve()
    new_failures = find_new_failures(Path(args.current), Path(args.baseline))
    good_base = _resolve_good_base(repo_root, args.lookback)

    results: list[BisectResult] = []
    if new_failures and good_base:
        deadline = time.monotonic() + max(10, args.timeout_seconds)
        for nodeid in new_failures[: max(1, args.max_tests)]:
            res = bisect_nodeid(
                nodeid,
                cwd=repo_root,
                good_ref=good_base,
                max_steps=args.max_steps,
                deadline_monotonic=deadline,
            )
            results.append(res)

    report = format_report(results, total_new_failures=len(new_failures), good_base=good_base)
    if args.report:
        Path(args.report).write_text(report, encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
