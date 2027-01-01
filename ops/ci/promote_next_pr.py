#!/usr/bin/env python3
"""Wake the next eligible PR after a rank-1 merge/hold/fail (queue-advance SSOT).

বাংলা (fix(ci) #3166, future-work #5 — 2026-12-31): rank-1 PR মার্জ/হোল্ড/ফেইল হলে পরবর্তী
eligible PR-কে জাগানোর **একক ইঞ্জিন** — আগে এই লজিক কেবল ci-pr-এর in-run `promote-next`
জবের inline শেলে ছিল; native auto-merge/bot merge মূল main-push হয়ে গেলে কোনো জব-ই পরের
PR জাগাত না (লাইভ প্রমাণ: #3155 মার্জের পরেও #3156 ঘুমিয়ে ছিল, queue file stale)।
Eligible = open, non-draft, same-repo, `hold:owner-review` নেই, CONFLICTING নয়, এবং
বাকি স্ট্যাটাস-চেক লাল নয় (Dynamic Rank-1 Gate-এর স্কিপ-লাল বাদ)। জাগানোর মাধ্যম:
update-branch (নতুন synchronize CI run), নয়তো সর্বশেষ PR-CI run-এর bounded rerun
(attempt ≥ 2 বা run ≥ 2 হলে নয় — অন্ধ auto-recheck লুপ নয়)।

Usage:
  python3 ops/ci/promote_next_pr.py --repo Supremeai-bd/supremeai [--exclude 3156]
"""
from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404 - static list-argv gh invocation only
from typing import Any, Callable

Gh = Callable[[list[str]], subprocess.CompletedProcess]

#: বাংলা: বাদ-দেওয়া চেক-নাম — নন-rank-1 PR-এ এটা skipped থাকাই স্বাভাবিক, লাল নয়।
IGNORED_CHECKS = {"Dynamic Rank-1 Gate"}
#: বাংলা: এই conclusion-গুলো থাকলে eligible নয় (promote-next-এর আগের চুক্তি হুবহু)।
RED_CONCLUSIONS = ("FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE")
#: বাংলা: সাধারণ rerun সীমা ২; তবে Rank-2 অবস্থায় ভারী চেক (PR Checks) skipped থাকলে
#: প্রথমবার Rank-1 হয়ে জাগার জন্য সীমা ৪ পর্যন্ত বাড়ানো হয় (অন্ধ লুপ নয়, bounded)।
MAX_AUTO_RECHECKS = 2
MAX_AUTO_RECHECKS_WHEN_RANK2_SKIPPED = 4


def _heavy_lane_was_skipped(pr: dict[str, Any]) -> bool:
    """বাংলা: PR-টির ভারী Tier-1 চেক Rank-2 হিসেবে skipped ছিল কি না।"""
    for check in pr.get("statusCheckRollup") or []:
        name = str(check.get("name") or "")
        if name.startswith("PR Checks (Tier 1") and str(check.get("conclusion") or "").upper() == "SKIPPED":
            return True
    return False

LIST_JQ = (
    "[.[] | select(.number != {exclude}) | select(.isDraft == false) | "
    "select(([.labels[]?.name] | index(\"hold:owner-review\")) == null) | "
    "select(.mergeable != \"CONFLICTING\") | "
    "select(([.statusCheckRollup[]? | select(.name != \"Dynamic Rank-1 Gate\") | "
    "select((.conclusion // \"\") | IN(\"FAILURE\", \"ERROR\", \"CANCELLED\", \"TIMED_OUT\", "
    "\"ACTION_REQUIRED\", \"STARTUP_FAILURE\"))] | length) == 0)] | sort_by(.number)"
)


def _gh(args: list[str]) -> subprocess.CompletedProcess:  # nosec B603 B607 - static argv, shell=False
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=False)


def eligible_next_prs(repo: str, exclude: int, gh: Gh = _gh) -> list[dict[str, Any]]:
    """বাংলা: সর্বনিম্ন-নম্বরের পরের eligible PR-তালিকা (ছোট থেকে সাজানো)।"""
    res = gh(["pr", "list", "--repo", repo, "--base", "main", "--state", "open",
              "--json", "number,isDraft,headRefName,headRefOid,labels,mergeable,statusCheckRollup",
              "--jq", LIST_JQ.format(exclude=exclude)])
    if res.returncode != 0:
        return []
    try:
        return json.loads(res.stdout or "[]")
    except ValueError:
        return []


def _has_in_progress_checks(pr: dict[str, Any]) -> bool:
    """বাংলা মন্তব্য: PR-টির কোনো check-run (status) বা commit-status (state)
    IN_PROGRESS/QUEUED/PENDING থাকলে মাঝপথে update-branch চালিয়ে CI cancel করা যাবে না।"""
    for check in pr.get("statusCheckRollup") or []:
        status = str(check.get("status") or "").upper()
        state = str(check.get("state") or "").upper()
        if status in ("IN_PROGRESS", "QUEUED", "PENDING") or state == "PENDING":
            return True
    return False


def _all_gates_already_green(pr: dict[str, Any]) -> bool:
    """বাংলা মন্তব্য: core-pr-ci/all-gates ইতিমধ্যে SUCCESS হলে (এবং strict: false)
    অযথা update-branch করে আবার CI না চালিয়ে সরাসরি merge করা যাবে।"""
    for check in pr.get("statusCheckRollup") or []:
        ctx = str(check.get("context") or check.get("name") or "")
        state = str(check.get("state") or check.get("conclusion") or "").upper()
        if ctx == "core-pr-ci/all-gates" and state == "SUCCESS":
            return True
    return False


def wake_next_pr(repo: str, exclude: int | None = None, gh: Gh = _gh) -> dict[str, Any]:
    """বাংলা: পরের eligible PR-কে সরাসরি merge (ইতিমধ্যে green হলে), নয়তো update-branch/rerun দিয়ে জাগানো।"""
    exclude = -1 if exclude is None else int(exclude)
    candidates = eligible_next_prs(repo, exclude, gh)
    if not candidates:
        return {"woke": None, "reason": "no_eligible_pr"}
    nxt = candidates[0]
    number, branch, head = int(nxt["number"]), str(nxt["headRefName"]), str(nxt["headRefOid"])
    if _has_in_progress_checks(nxt):
        print(f"::notice::PR #{number} already has in-progress checks; skipping update-branch to avoid cancelling CI.")
        return {"woke": None, "reason": "already_in_progress", "pr": number}
    if _all_gates_already_green(nxt):
        mrg = gh(["pr", "merge", str(number), "--repo", repo, "--squash"])
        if mrg.returncode == 0:
            print(f"::notice::PR #{number} already passed core-pr-ci/all-gates — merged directly without redundant rerun.")
            return {"woke": number, "branch": branch, "action": "direct_merge"}
        print(f"::notice::PR #{number} already passed core-pr-ci/all-gates (awaiting approval/merge); skipping update-branch to avoid wiping green CI.")
        return {"woke": None, "reason": "already_green_awaiting_approval", "pr": number}
    upd = gh(["api", "-X", "PUT", f"repos/{repo}/pulls/{number}/update-branch"])
    if upd.returncode == 0:
        print(f"::notice::Updated branch {branch} (PR #{number}) against main; fresh synchronize CI triggered.")
        return {"woke": number, "branch": branch, "action": "update_branch"}
    # বাংলা: update refused (base-এ নতুন কমিট নেই) → bounded rerun — অন্ধ লুপ নয়।
    info = gh(["run", "list", "--repo", repo, "--branch", branch, "--workflow", "PR CI",
              "--limit", "10", "--json", "databaseId,headSha,status"])
    try:
        runs = [r for r in json.loads(info.stdout or "[]") if r.get("headSha") == head] if info.returncode == 0 else []
    except ValueError:
        runs = []
    if runs:
        run_id = runs[0].get("databaseId")
        if isinstance(run_id, int):
            attempt, count = 1, 1
            detail = gh(["api", f"repos/{repo}/actions/runs/{run_id}"])
            try:
                attempt = int(json.loads(detail.stdout or "{}").get("run_attempt") or 1)
            except (ValueError, TypeError):
                pass
            wfl = gh(["api", f"repos/{repo}/actions/workflows/ci-pr.yml/runs?head_sha={head}&per_page=10"])
            try:
                count = int(json.loads(wfl.stdout or "{}").get("total_count") or 1)
            except (ValueError, TypeError):
                pass
            max_rechecks = (
                MAX_AUTO_RECHECKS_WHEN_RANK2_SKIPPED
                if _heavy_lane_was_skipped(nxt)
                else MAX_AUTO_RECHECKS
            )
            if attempt >= max_rechecks or count >= max_rechecks:
                print(f"::notice::PR #{number} reached max auto-rechecks (attempt={attempt}, runs={count}, limit={max_rechecks}); "
                      "manual rerun or new commit required.")
                return {"woke": None, "reason": "max_auto_rechecks", "pr": number}
            rr = gh(["run", "rerun", str(run_id), "--repo", repo])
            if rr.returncode == 0:
                print(f"::notice::Branch {branch} already up-to-date; rerunning PR-CI run {run_id}.")
                return {"woke": number, "branch": branch, "action": "rerun_ci"}
    return {"woke": None, "reason": "nothing_to_wake", "pr": number}


def main(argv: list[str] | None = None, gh: Gh = _gh) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="Supremeai-bd/supremeai")
    parser.add_argument("--exclude", type=int, default=None,
                        help="বাংলা: চলমান/মার্জ-হওয়া PR-এর নম্বর বাদ (ci-pr in-run ব্যবহারে দরকার)।")
    args = parser.parse_args(argv)
    print(json.dumps(wake_next_pr(args.repo, args.exclude, gh)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
