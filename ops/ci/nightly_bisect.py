#!/usr/bin/env python3
"""On-failure bounded `git bisect` helper for the nightly full-suite ratchet job.

# বাংলা মন্তব্য: Nightly `full-suite-ratchet` গেট লাল হলে baseline-এর বাইরে নতুন fail হওয়া
# deterministic pytest nodeid-গুলোর ওপর bounded `git bisect` চালিয়ে culprit commit/PR বের করে।
# সবসময় non-blocking (default exit 0) এবং `finally:`-এ `git bisect reset` নিশ্চিত করে।
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess  # nosec B404 - list-argv git/pytest only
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
    return sorted(
        nodeid for nodeid in (_load_known_red(current_path) - _load_known_red(baseline_path))
        if ".py" in nodeid
    )


def extract_pr_number(subject: str) -> str | None:
    """commit subject থেকে `(#1234)` ফরম্যাটের PR নম্বর বের করে।"""
    m = _PR_NUMBER_RE.search(subject)
    return m.group(1) if m else None


def _run_git(args: list[str], cwd: Path, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # nosec B603 B607 - static git argv, shell=False
        ["git", *args], cwd=str(cwd), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, check=False,
    )


def _resolve_good_base(cwd: Path, lookback: int) -> str | None:
    """first-parent ইতিহাসে `lookback` ধাপ পেছনের commit SHA বের করে।"""
    proc = _run_git(["rev-list", "--first-parent", f"-n{lookback + 1}", "HEAD"], cwd=cwd)
    if proc.returncode != 0:
        return None
    commits = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return commits[-1] if len(commits) >= 2 else None


def _run_test_cmd(nodeid: str, cwd: Path, test_cmd_template: list[str], timeout: int) -> int:
    """নির্দিষ্ট nodeid-এর জন্য pytest (বা কাস্টম কমান্ড) চালিয়ে exit code ফেরত দেয়।"""
    cmd = [part.replace("{nodeid}", nodeid) for part in test_cmd_template]
    try:
        return subprocess.run(  # nosec B603 - operator-configured test argv template, shell=False
            cmd, cwd=str(cwd), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, check=False,
        ).returncode
    except subprocess.TimeoutExpired:
        return 124


def _read_commit_meta(sha: str, cwd: Path) -> tuple[str, str]:
    """commit SHA থেকে (subject, author) ফেরত দেয়।"""
    proc = _run_git(["show", "-s", "--format=%s%n%an", sha], cwd=cwd)
    if proc.returncode != 0:
        return ("", "")
    lines = proc.stdout.splitlines()
    return (lines[0].strip() if len(lines) >= 1 else "", lines[1].strip() if len(lines) >= 2 else "")


def _remaining_budget(per_step_timeout: int, deadline_monotonic: float | None) -> int:
    if deadline_monotonic is None:
        return per_step_timeout
    return max(0, min(per_step_timeout, int(deadline_monotonic - time.monotonic())))


def _found_result(nodeid: str, out: str, cwd: Path, steps_run: int) -> BisectResult | None:
    m = _FIRST_BAD_RE.search(out)
    if not m:
        return None
    sha = m.group(1)
    subject, author = _read_commit_meta(sha, cwd)
    return BisectResult(
        nodeid=nodeid, status="found", culprit_sha=sha, culprit_subject=subject,
        culprit_author=author, pr_number=extract_pr_number(subject), steps_run=steps_run,
    )


def _run_bisect_loop(
    nodeid: str, cwd: Path, template: list[str], initial_stdout: str,
    max_steps: int, per_step_timeout: int, deadline_monotonic: float | None,
) -> BisectResult:
    """bisect binary-search ধাপগুলো চালিয়ে culprit, timeout, cap বা error ফলাফল ফেরত দেয়।"""
    steps_run = 0
    last_stdout = initial_stdout
    while steps_run < max_steps:
        if (found := _found_result(nodeid, last_stdout, cwd, steps_run)) is not None:
            return found
        rem = _remaining_budget(per_step_timeout, deadline_monotonic)
        if rem <= 0:
            return BisectResult(
                nodeid=nodeid, status="timeout", steps_run=steps_run,
                detail="time budget exhausted during bisect",
            )
        verdict = "good" if _run_test_cmd(nodeid, cwd, template, timeout=rem) == 0 else "bad"
        steps_run += 1
        step_proc = _run_git(["bisect", verdict], cwd=cwd)
        last_stdout = step_proc.stdout + "\n" + step_proc.stderr
        if step_proc.returncode != 0:
            return BisectResult(
                nodeid=nodeid, status="error", steps_run=steps_run,
                detail=f"git bisect {verdict} failed: {step_proc.stderr.strip()}",
            )
    if (found := _found_result(nodeid, last_stdout, cwd, steps_run)) is not None:
        return found
    return BisectResult(
        nodeid=nodeid, status="cap_reached", steps_run=steps_run,
        detail=f"reached max_steps={max_steps} without converging",
    )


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
        sys.executable, "-m", "pytest", "{nodeid}", "-o", "addopts=",
        "-q", "-p", "no:cacheprovider", f"--timeout={per_step_timeout}",
    ]
    rem = _remaining_budget(per_step_timeout, deadline_monotonic)
    if rem <= 0:
        return BisectResult(nodeid=nodeid, status="timeout", detail="time budget exhausted before start")
    if _run_test_cmd(nodeid, cwd, template, timeout=rem) == 0:
        return BisectResult(
            nodeid=nodeid, status="skipped_flaky",
            detail="passed on HEAD retry — likely flaky, skipped bisect",
        )

    sym = _run_git(["symbolic-ref", "--short", "HEAD"], cwd=cwd)
    orig_ref = sym.stdout.strip() if sym.returncode == 0 and sym.stdout.strip() else _run_git(
        ["rev-parse", "HEAD"], cwd=cwd
    ).stdout.strip()

    try:
        co_good = _run_git(["checkout", "--quiet", good_ref], cwd=cwd)
        if co_good.returncode != 0:
            return BisectResult(
                nodeid=nodeid, status="error",
                detail=f"checkout good_ref {good_ref[:10]} failed: {co_good.stderr.strip()}",
            )
        rem = _remaining_budget(per_step_timeout, deadline_monotonic)
        if rem <= 0:
            return BisectResult(nodeid=nodeid, status="timeout", detail="time budget exhausted at good_ref")
        good_rc = _run_test_cmd(nodeid, cwd, template, timeout=rem)
        if good_rc != 0:
            return BisectResult(
                nodeid=nodeid, status="skipped_already_red",
                detail=f"also fails at lookback base {good_ref[:10]} (rc={good_rc})",
            )

        _run_git(["checkout", "--quiet", orig_ref], cwd=cwd)
        start2 = _run_git(["bisect", "start", "--first-parent", "HEAD", good_ref], cwd=cwd)
        if start2.returncode != 0:
            start2 = _run_git(["bisect", "start", "HEAD", good_ref], cwd=cwd)
        if start2.returncode != 0:
            return BisectResult(
                nodeid=nodeid, status="error",
                detail=f"git bisect start HEAD {good_ref[:10]} failed: {start2.stderr.strip()}",
            )
        return _run_bisect_loop(
            nodeid, cwd, template, start2.stdout, max_steps, per_step_timeout, deadline_monotonic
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

    lines.extend([
        f"- Analyzed **{len(results)}** of **{total_new_failures}** new failure(s) "
        f"(lookback base: `{good_base[:10] if good_base else 'unknown'}`).",
        "",
        "| Test NodeID | Status | Culprit Commit | PR | Steps | Detail |",
        "|---|---|---|---|---|---|",
    ])
    for r in results:
        sha_cell = f"`{r.culprit_sha[:10]}`" if r.culprit_sha else "—"
        pr_cell = f"#{r.pr_number}" if r.pr_number else "—"
        detail = (r.culprit_subject or r.detail or "—").replace("|", "\\|")
        lines.append(f"| `{r.nodeid}` | `{r.status}` | {sha_cell} | {pr_cell} | {r.steps_run} | {detail} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Nightly on-failure bounded git bisect culprit finder.")
    parser.add_argument("--current", required=True, help="Path to full-suite-current.json")
    parser.add_argument("--baseline", default=str(_DEFAULT_BASELINE), help="Path to full-suite-baseline.json")
    parser.add_argument("--lookback", type=int, default=30, help="First-parent commits to look back")
    parser.add_argument("--max-tests", type=int, default=3, help="Max failed tests to bisect")
    parser.add_argument("--max-steps", type=int, default=6, help="Max bisect steps per test")
    parser.add_argument("--timeout-seconds", type=int, default=300, help="Total wall-clock budget in seconds")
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
            results.append(bisect_nodeid(
                nodeid, cwd=repo_root, good_ref=good_base,
                max_steps=args.max_steps, deadline_monotonic=deadline,
            ))

    report = format_report(results, total_new_failures=len(new_failures), good_base=good_base)
    if args.report:
        Path(args.report).write_text(report, encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
