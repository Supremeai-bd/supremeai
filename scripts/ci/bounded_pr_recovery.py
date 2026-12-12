#!/usr/bin/env python3
"""bounded_pr_recovery — কনফ্লিক্ট-সমাধান ও সীমিত failed-job রিরান হেল্পার।

বাংলা মন্তব্য: `main`-এ নতুন merge হলে ওপেন held PR-গুলোর কনফ্লিক্ট কেটে গেছে কি না
চেক করে (০ রানার খরচ) এবং `hold:ci-failed` PR-গুলোর জন্য per-SHA সর্বোচ্চ N বার
এবং এক ব্যাচে সর্বোচ্চ M টি `gh run rerun --failed` চালায়, যাতে ইনফিনিট লুপ না হয়।
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from typing import Any

MAX_RERUNS_PER_SHA = int(os.environ.get("BOUNDED_PR_MAX_RERUNS_PER_SHA", "1"))
MAX_BATCH = int(os.environ.get("BOUNDED_PR_MAX_BATCH", "2"))
_MARKER_RE = re.compile(r"<!--\s*bounded-ci-rerun:([0-9a-fA-F]+):(\d+)\s*-->")

#: বাংলা: এই লেবেলগুলো থাকলে Rank-1-ও নিজে থেকে জাগানো নিষেধ (hold প্রথম)।
HOLDING_LABELS = frozenset({
    "hold:ci-failed", "hold:owner-review", "queue:needs-owner-review", "queue:needs-fix",
    "queue:merge-conflict", "hold:merge-conflict", "hold:fold-conflict", "ai:low-value",
})


#: বাংলা: এই job event payload-এর base যাচাই করে — base সরলে rerun-এ কখনো সবুজ হয় না।
STALE_BASE_JOB = "Tier 1: Guardian review"

#: বাংলা (owner, ২০২৬-১২-১১): একই SHA-তে কিছু না বদলে rerun শুধু infra-ব্যর্থতায় অর্থবহ। কোডের লাল (guard/test)
#: আবার লাল হয় — নতুন PR commit বা প্রাসঙ্গিক main পরিবর্তনের (failed_pr_retry) অপেক্ষা।
INFRA_PATTERNS = re.compile(
    r"shutdown signal|lost communication|no space left on device|rate limit|\bHTTP(?: error)? 5\d\d\b"
    r"|status(?: code)?:? 5\d\d\b|bad gateway|service unavailable|internal server error|ECONNRESET|ETIMEDOUT"
    r"|connection (?:reset|refused|timed out)|could not resolve host|\btimed out\b"
    r"|exceeded the maximum execution time|operation was canceled|TLS handshake",
    re.IGNORECASE,
)


def infra_failure(jobs: list[dict[str, Any]], notes_of: Any) -> bool | None:
    """বাংলা: failed job-গুলো infra-কারণে? True/False; প্রমাণ পড়া না গেলে None (পুরোনো আচরণ: একবার rerun)।"""
    failed = [j for j in jobs if j.get("conclusion") in ("failure", "timed_out", "cancelled")]
    if not failed:
        return None
    if any(j.get("conclusion") in ("timed_out", "cancelled") for j in failed):
        return True
    try:
        messages = [str(n.get("message") or "") for j in failed for n in notes_of(j) or []]
    except Exception:  # noqa: BLE001 - unknown evidence keeps the bounded single rerun
        return None
    return any(INFRA_PATTERNS.search(m) for m in messages)


def parse_rerun_count(comments: list[str], head_sha: str) -> int:
    """Return max recorded bounded-ci-rerun count for `head_sha`[:12]."""
    short = (head_sha or "")[:12]
    if not short:
        return 0
    best = 0
    for body in comments:
        for sha_part, count_str in _MARKER_RE.findall(body or ""):
            if sha_part == short:
                best = max(best, int(count_str))
    return best


def plan_recovery(
    prs: list[dict[str, Any]],
    *,
    max_reruns_per_sha: int = MAX_RERUNS_PER_SHA,
    max_batch: int = MAX_BATCH,
) -> dict[str, Any]:
    """Compute conflict-unhold, green-CI-unhold, and bounded failed-job reruns."""
    unhold_conflict: list[int] = []
    unhold_ci: list[int] = []
    reruns: list[dict[str, Any]] = []
    skipped_cap: list[int] = []
    skipped_batch: list[int] = []
    skipped_code: list[int] = []

    for pr in prs:
        if pr.get("isDraft"):
            continue
        num = int(pr["number"])
        labels = set(pr.get("labels") or [])
        mergeable = str(pr.get("mergeable") or "")
        head_sha = str(pr.get("headRefOid") or "")
        latest_run = pr.get("latest_run") or {}
        conclusion = str(latest_run.get("conclusion") or "").lower()
        run_id = latest_run.get("id")

        if "queue:needs-fix" in labels and mergeable == "MERGEABLE":
            unhold_conflict.append(num)

        # বাংলা (স্তর-১, ২০২৬-১২-১১): Rank-1, hold-মুক্ত PR-এর latest run `cancelled` হলে (concurrency
        # superseded-এর বাইরে আসল cancel/timeout) — একই SHA-তে bounded ১ বার `--failed` rerun। head moved
        # হলে skip (নতুন push-এর নিজের CI আছে); BEHIND হলে rerun নয়, update-branch (stale base)।
        if (
            "queue:rank-1" in labels
            and not (labels & HOLDING_LABELS)
            and conclusion == "cancelled"
            and run_id
            and mergeable not in ("CONFLICTING",)
            # বাংলা (#2197 follow-up): fail-fast-এ বাতিল run-ও `cancelled` — সেখানে আসল লাল job থাকে; rerun আবার
            # লাল হবে, তাই সেই সীমিত rerun নষ্ট নয়। শুধু কোনো job `failure` নয় এমন (সত্যিকারের বাধাপ্রাপ্ত) run জাগাও।
            and not latest_run.get("failed_jobs")
        ):
            used = parse_rerun_count(list(pr.get("comments") or []), head_sha)
            if used < max_reruns_per_sha:
                reruns.append(
                    {
                        "number": num,
                        "run_id": int(run_id),
                        "short_sha": head_sha[:12],
                        "next_count": used + 1,
                        "action": "update_branch" if pr.get("mergeStateStatus") == "BEHIND" else "rerun_failed",
                        "head_sha": head_sha,
                        "reason": "rank1_cancelled",
                    }
                )
            else:
                skipped_cap.append(num)
            continue

        if "hold:ci-failed" not in labels:
            continue
        if conclusion == "success":
            unhold_ci.append(num)
            continue
        if "queue:needs-fix" in labels or mergeable == "CONFLICTING":
            continue
        if conclusion != "failure" or not run_id:
            continue

        used = parse_rerun_count(list(pr.get("comments") or []), head_sha)
        if used >= max_reruns_per_sha:
            skipped_cap.append(num)
            continue
        # বাংলা (২০২৬-১২-১০, #2061): `--failed` rerun পুরনো event payload (পুরনো base) নিয়ে চলে। PR BEHIND আর
        # guardian লাল (base-যাচাই) হলে rerun নিশ্চিত আবার লাল — একমাত্র অর্থবহ কাজ নতুন base: update-branch।
        stale = pr.get("mergeStateStatus") == "BEHIND" and any(
            name.startswith(STALE_BASE_JOB) for name in latest_run.get("failed_jobs") or [])
        if not stale and latest_run.get("infra") is False:
            skipped_code.append(num)  # বাংলা: কোডের লাল — একই SHA-র rerun আবার লাল হতো
            continue
        if len(reruns) < max_batch:
            reruns.append(
                {
                    "number": num,
                    "run_id": int(run_id),
                    "short_sha": head_sha[:12],
                    "next_count": used + 1,
                    "action": "update_branch" if stale else "rerun_failed",
                    "head_sha": head_sha,
                }
            )
        else:
            skipped_batch.append(num)

    return {
        "unhold_conflict": unhold_conflict,
        "unhold_ci": unhold_ci,
        "reruns": reruns,
        "skipped_cap": skipped_cap,
        "skipped_batch": skipped_batch,
        "skipped_code": skipped_code,
    }


def _gh() -> str:
    # বাংলা: bandit B607 — partial path নয়, PATH থেকে পুরো পথ; না পেলে CalledProcessError-এর মতোই ব্যর্থ।
    path = shutil.which("gh")
    if not path:
        raise subprocess.CalledProcessError(127, ["gh"], stderr="gh CLI not found on PATH")
    return path


def _gh_json(args: list[str]) -> Any:
    res = subprocess.run([_gh(), *args], capture_output=True, text=True, check=True)  # nosec B603 - list-argv, shell=False
    return json.loads(res.stdout or "[]")


def _gh_run(args: list[str], *, dry_run: bool) -> None:
    if dry_run:
        print(f"[dry-run] gh {' '.join(args)}")
        return
    subprocess.run([_gh(), *args], capture_output=True, text=True, check=True)  # nosec B603 - list-argv, shell=False


def _live_head(repo: str, number: int) -> str:
    """বাংলা: rerun-এর ঠিক আগে PR-এর বর্তমান head (অজানা হলে "" — তখন rerun নয়)।"""
    try:
        return str(((_gh_json(["api", f"repos/{repo}/pulls/{number}"]) or {}).get("head") or {}).get("sha") or "")
    except (subprocess.CalledProcessError, ValueError, AttributeError):
        return ""


def _fetch_held_prs(repo: str) -> list[dict[str, Any]]:
    raw_prs = _gh_json(
        [
            "pr",
            "list",
            "--repo",
            repo,
            "--state",
            "open",
            "--limit",
            "100",
            "--json",
            "number,isDraft,mergeable,mergeStateStatus,headRefOid,labels,comments",
        ]
    )
    enriched: list[dict[str, Any]] = []
    for item in raw_prs:
        labels = [lbl["name"] for lbl in (item.get("labels") or [])]
        # বাংলা (স্তর-১): Rank-1 PR-ও নাও — cancelled-run wake তাদের জন্যই (hold থাকলে plan পরে বাদ দেয়)।
        if "queue:needs-fix" not in labels and "hold:ci-failed" not in labels and "queue:rank-1" not in labels:
            continue
        sha = str(item.get("headRefOid") or "")
        latest_run: dict[str, Any] = {}
        if ("hold:ci-failed" in labels or "queue:rank-1" in labels) and sha:
            runs = _gh_json(
                [
                    "run",
                    "list",
                    "--repo",
                    repo,
                    "--commit",
                    sha,
                    # বাংলা: workflow-নির্দিষ্ট — নইলে একই commit-এর সবুজ "PR Queue Controller" run-কে CI ধরা হতো।
                    "--workflow",
                    "unified-pipeline.yml",
                    "--limit",
                    "1",
                    "--json",
                    "databaseId,status,conclusion",
                ]
            )
            if runs:
                latest_run = {
                    "id": runs[0].get("databaseId"),
                    "status": runs[0].get("status"),
                    "conclusion": runs[0].get("conclusion"),
                }
                if latest_run["conclusion"] in ("failure", "cancelled"):
                    view = _gh_json(["run", "view", str(latest_run["id"]), "--repo", repo, "--json", "jobs"])
                    jobs = (view or {}).get("jobs") or []
                    latest_run["failed_jobs"] = [str(j.get("name") or "") for j in jobs
                                                 if j.get("conclusion") == "failure"]
                    if latest_run["conclusion"] == "failure":
                        latest_run["infra"] = infra_failure(jobs, lambda j: _gh_json(
                            ["api", f"repos/{repo}/check-runs/{j['databaseId']}/annotations?per_page=50"]))
        enriched.append(
            {
                "number": item["number"],
                "isDraft": bool(item.get("isDraft")),
                "mergeable": item.get("mergeable"),
                "mergeStateStatus": item.get("mergeStateStatus"),
                "headRefOid": sha,
                "labels": labels,
                "comments": [c.get("body", "") for c in (item.get("comments") or [])],
                "latest_run": latest_run,
            }
        )
    return enriched


def _apply_plan(repo: str, plan: dict[str, Any], *, dry_run: bool) -> list[str]:
    errors: list[str] = []
    for num in plan["unhold_conflict"]:
        try:
            # বাংলা: `gh pr edit` এই repo-তে ভাঙা (Projects-classic GraphQL error) — label REST API-তে সরাই।
            _gh_run(["api", "-X", "DELETE", f"repos/{repo}/issues/{num}/labels/queue%3Aneeds-fix"], dry_run=dry_run)
        except subprocess.CalledProcessError as exc:
            errors.append(f"PR #{num} unhold_conflict failed: {exc.stderr.strip()}")
    for num in plan["unhold_ci"]:
        try:
            # বাংলা: `gh pr edit` এই repo-তে ভাঙা (Projects-classic GraphQL error) — label REST API-তে সরাই।
            _gh_run(["api", "-X", "DELETE", f"repos/{repo}/issues/{num}/labels/hold%3Aci-failed"], dry_run=dry_run)
        except subprocess.CalledProcessError as exc:
            errors.append(f"PR #{num} unhold_ci failed: {exc.stderr.strip()}")
    for item in plan["reruns"]:
        num = item["number"]
        marker = f"<!-- bounded-ci-rerun:{item['short_sha']}:{item['next_count']} -->"
        what = "was cancelled (Rank-1 wake)" if item.get("reason") == "rank1_cancelled" else "failed"
        msg = (f"{marker}\n🔄 Auto-updated the branch: run `{item['run_id']}` {what} on a base main has since moved "
               f"past (a rerun would re-test the stale base), attempt {item['next_count']}."
               if item.get("action") == "update_branch" else
               f"{marker}\n🔄 Auto-reran CI jobs that {what} (run `{item['run_id']}`, attempt {item['next_count']}).")
        try:
            if item.get("action") == "update_branch":
                _gh_run(["api", "-X", "PUT", f"repos/{repo}/pulls/{num}/update-branch",
                         "-f", f"expected_head_sha={item['head_sha']}"], dry_run=dry_run)
            elif not dry_run and _live_head(repo, num) != item.get("head_sha"):
                # বাংলা (step-0): plan আর rerun-এর মাঝে নতুন push — পুরনো head-এর rerun একই concurrency group-এ
                # নতুন head-এর চলমান run বাতিল করত। নতুন push নিজের CI পায়; এখানে কিছু নয়।
                print(f"::notice::PR #{num} head moved since planning — skipped the stale rerun of run {item['run_id']}.")
                continue
            else:
                _gh_run(["run", "rerun", str(item["run_id"]), "--repo", repo, "--failed"], dry_run=dry_run)
            _gh_run(["pr", "comment", str(num), "--repo", repo, "--body", msg], dry_run=dry_run)
        except subprocess.CalledProcessError as exc:
            errors.append(f"PR #{num} rerun failed: {exc.stderr.strip()}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bounded PR recovery for held/conflicted PRs.")
    parser.add_argument("--repo", default="Supremeai-bd/supremeai")
    parser.add_argument("--max-reruns-per-sha", type=int, default=MAX_RERUNS_PER_SHA)
    parser.add_argument("--max-batch", type=int, default=MAX_BATCH)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    try:
        prs = _fetch_held_prs(args.repo)
    except (subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        print(f"ERROR: failed to fetch held PRs: {exc}", file=sys.stderr)
        return 1

    plan = plan_recovery(
        prs,
        max_reruns_per_sha=max(0, args.max_reruns_per_sha),
        max_batch=max(0, args.max_batch),
    )
    errors = _apply_plan(args.repo, plan, dry_run=args.dry_run)
    if args.json:
        print(json.dumps({**plan, "errors": errors}, ensure_ascii=False))
    else:
        print(
            "bounded_pr_recovery:",
            f"unhold_conflict={plan['unhold_conflict']}",
            f"unhold_ci={plan['unhold_ci']}",
            f"reruns={[r['number'] for r in plan['reruns']]}",
            f"skipped_cap={plan['skipped_cap']}",
            f"skipped_batch={plan['skipped_batch']}",
            f"skipped_code={plan['skipped_code']}",
        )
    for err in errors:
        print(f"::warning::{err}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
