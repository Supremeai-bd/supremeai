#!/usr/bin/env python3
"""PR priority-retry stage (roadmap Plan A2) — আগের ব্যর্থ চেক আগে চালায়।

প্রবাহ: PR push → fast-preflight → **এই stage** (failed job recheck, একই SHA-এর পূর্ববর্তী attempt সহ) → Dynamic Rank-1 gate (pass হলেই rank list) → serial
required-check lane. এই stage trusted GitHub API (read-only)
থেকে একই PR-এর সর্বশেষ completed পূর্ববর্তী run-এর failed job খোঁজে (failure-cancel
হওয়া workflow-সহ), পরিচিত ম্যাপযোগ্য job (ব্যাটারি/গার্ড শার্ড) বর্তমান SHA-তে
আগে চালায়।

নিরাপত্তা (প্রমাণিত CodeQL ব্যারিয়ার — render_mesh_parity নীতি):
- API-নিয়ন্ত্রিত কোনো মান সরাসরি print/log-এ নয় — safe_token/detail_text;
  exception থেকে শুধু type(exc).__name__ (বিস্তারিত _logger.warning-এ)।
- কমান্ড constant argv থেকে আসে (priority_retry_map) — বাইরের ডেটা argv-তে নয়।
- API ত্রুটি/অস্পষ্টতা = খালি retry তালিকা; বর্তমান serial CI lane চলবে, exit 0।
- mapped কমান্ড নিজে ব্যর্থ হলেই শুধু exit 1 (এটাই fail-fast গেট)।
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess  # nosec B404 - static list-argv tool invocation only
import sys
import tempfile
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import quote

if __package__:
    from .priority_retry_map import (
        failed_job_names,
        map_jobs_to_commands,
        select_prior_run,
    )
    from .render_mesh_parity import safe_token
else:
    from priority_retry_map import (
        failed_job_names,
        map_jobs_to_commands,
        select_prior_run,
    )
    from render_mesh_parity import safe_token

_logger = logging.getLogger(__name__)

# রিপোর্ট-কোডের ধ্রুবক টেবিল (dynamic স্ট্রিং নয় — clear-text ব্যারিয়ার)。
# বাংলা: tuple-of-pairs থেকে dict — dict-literal key (`retry_pass`) bandit B105-এ
# ভুয়া "hardcoded password" ধরা পড়ে; key/মান অপরিবর্তিত।
_DETAIL_PAIRS = (
    ("no_prior_run", "no usable prior run (continue full CI lane)"),
    ("unmapped", "some failed jobs unmapped (continue full CI lane)"),
    ("api_error", "prior-run discovery failed (continue full CI lane)"),
    ("retry_pass", "mapped retries passed on this SHA"),
    ("retry_fail", "mapped retry failed on this SHA"),
    ("nothing_mapped", "no mapped failed jobs to retry"),
)
DETAIL_TEXT = dict(_DETAIL_PAIRS)


def detail_text(code: object) -> str:
    if isinstance(code, str):
        for known, text in DETAIL_TEXT.items():
            if code == known:
                return text
    return "n/a"


def _api_json(url: str, token: str) -> tuple[int, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "SupremeAI-Priority-Retry",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - env-owned https API URL (fixed scheme/host)
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        return exc.code, {}
    except Exception:  # noqa: BLE001 — fallback-ই ডিফল্ট আচরণ
        return -1, {}


def discover_failed_jobs(
    repo: str,
    token: str,
    workflow: str,
    pr_number: int,
    current_sha: str,
    head_branch: str = "",
) -> list[str]:
    """সর্বশেষ উপযুক্ত পূর্ববর্তী run-এর failed job নাম; যেকোনো অস্পষ্টতা = []।"""
    # বাংলা (owner direction ২০২৬-১২-২১): branch-স্কোপড window — event filter নয়
    # (pull_request_review run-ও আসে) এবং ৩০-run unscoped window-তে অন্য PR-এর
    # runs এই PR-এর prior run উপেক্ষা করত। head_branch না থাকলে legacy fallback।
    if head_branch:
        runs_url = (
            f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/runs"
            f"?branch={quote(head_branch, safe='')}&per_page=10"
        )
    else:
        runs_url = (
            f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/runs"
            f"?event=pull_request&per_page=30"
        )
    status, runs = _api_json(runs_url, token)
    if status != 200:
        _logger.warning("runs api status %s", status)
        return []
    items = runs.get("workflow_runs") if isinstance(runs, dict) else None
    if not isinstance(items, list):
        return []
    pr_runs = []
    for run in items:
        if not isinstance(run, dict):
            return []
        prs = run.get("pull_requests")
        if not isinstance(prs, list):
            continue  # এই run PR-এর নয়
        matched_pr = any(isinstance(pr, dict) and pr.get("number") == pr_number for pr in prs)
        matched_branch = not prs and bool(head_branch) and run.get("head_branch") == head_branch
        if matched_pr or matched_branch:
            pr_runs.append(run)
    # Workflow-level conclusion may be `cancelled` after our failure-cancel job;
    # inspect its completed job conclusions so the failed shard is still retried.
    prior = select_prior_run([{"workflow_runs": pr_runs}], current_sha, allow_cancelled=True)
    if not prior:
        return []
    run_id = prior.get("id")
    if not isinstance(run_id, int):
        return []
    # GitHub exposes the latest attempt through the workflow-run jobs endpoint;
    # `attempts/latest` is not a valid attempt number and returns 404.
    jobs_status, jobs = _api_json(
        f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=100",
        token,
    )
    if jobs_status != 200:
        return []
    return failed_job_names([jobs])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--discover", action="store_true", help="আগের ব্যর্থ job খুঁজে ফাইলে লেখো")
    parser.add_argument("--run-mapped", action="store_true", help="ম্যাপ করা কমান্ড চালাও (fail-fast)")
    parser.add_argument("--current-sha", default="")
    parser.add_argument("--head-branch", default="")
    parser.add_argument("--pr", type=int, default=0)
    parser.add_argument("--jobs-file", default=os.path.join(tempfile.gettempdir(), "priority-failed-jobs.json"))
    parser.add_argument("--workflow", default="ci-pr.yml")
    args = parser.parse_args(argv)

    if args.discover:
        repo = os.environ.get("GITHUB_REPOSITORY") or ""
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
        pr_number = args.pr or 0
        if not pr_number:
            event_path = os.environ.get("GITHUB_EVENT_PATH") or ""
            if event_path and os.path.exists(event_path):
                try:
                    with open(event_path, encoding="utf-8") as fh:
                        event = json.load(fh)
                    pr_number = int((event.get("pull_request") or {}).get("number") or 0)
                except Exception as exc:  # noqa: BLE001
                    _logger.warning("event parse error: %s", type(exc).__name__)
                    pr_number = 0
        names: list[str] = []
        head_branch = args.head_branch or os.environ.get("GITHUB_HEAD_REF") or ""
        if repo and token and pr_number and args.current_sha:
            try:
                names = discover_failed_jobs(
                    repo,
                    token,
                    args.workflow,
                    pr_number,
                    args.current_sha,
                    head_branch=head_branch,
                )
            except Exception as exc:  # noqa: BLE001 — fallback
                _logger.warning("discover error: %s", type(exc).__name__)
                names = []
        with open(args.jobs_file, "w", encoding="utf-8") as fh:
            json.dump(names, fh)
        outputs = os.environ.get("GITHUB_OUTPUT")
        retry_commands, unmapped = map_jobs_to_commands(names)
        if outputs:
            with open(outputs, "a", encoding="utf-8") as fh:
                fh.write(f"has_retries={'true' if retry_commands else 'false'}\n")
        unmapped_set = set(unmapped)
        mapped_names = [name for name in names if name not in unmapped_set]
        if mapped_names:
            print(f"priority-retry: {len(mapped_names)} mapped failed job(s): " + ", ".join(safe_token(n) for n in mapped_names))
        if unmapped:
            print(f"priority-retry: {detail_text('unmapped')} — " + ", ".join(safe_token(n) for n in unmapped))
        if not names:
            print(f"priority-retry: {detail_text('no_prior_run')}")
        return 0

    if args.run_mapped:
        try:
            with open(args.jobs_file, encoding="utf-8") as fh:
                names = json.load(fh)
        except Exception as exc:  # noqa: BLE001
            _logger.warning("jobs-file error: %s", type(exc).__name__)
            return 0
        commands, unmapped = map_jobs_to_commands(names if isinstance(names, list) else [])
        if unmapped:
            # অজানা job-এর targeted rerun হয় না; বর্তমান serial lane তা স্বাভাবিকভাবে চালাবে।
            print(f"priority-retry: {detail_text('unmapped')} — " + ", ".join(safe_token(n) for n in unmapped))
        if not commands:
            print(f"priority-retry: {detail_text('nothing_mapped')}")
            return 0
        for cmd in commands:
            print("priority-retry: run " + " ".join(cmd))
            proc = subprocess.run(cmd, check=False)  # nosec B603 - constant argv from _RETRY_COMMANDS map
            if proc.returncode != 0:
                print(f"priority-retry: {detail_text('retry_fail')}")
                return 1
        print(f"priority-retry: {detail_text('retry_pass')}")
        return 0

    parser.error("একটি মোড নির্বাচন করুন: --discover বা --run-mapped")
    return 2


if __name__ == "__main__":
    sys.exit(main())
