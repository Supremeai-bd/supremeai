#!/usr/bin/env python3
"""Retired PR-run cancellation helper retained for tests/tooling, not main-pipeline wiring.

বাংলা: unified-pipeline-এর PR lane retired; workflow-level cancellation lives in ci-pr.yml.
This legacy helper can still model a superseded PR run for explicit tooling/tests, but it is
not invoked by unified-pipeline and has no authority over main push or deploy runs.
Historical context: it addressed three edge cases around stale PR reruns and duplicate runs:

1. **পুরনো head-এর rerun** (মানুষ/automation, attempt > 1): rerun একই concurrency group-এ ঢুকে **নতুন head-এর
   চলমান run-কেই** বাতিল করে, আর নিজে বাসি head পরীক্ষা করে — যার ফল কখনো land করে না (`--match-head-commit`)।
2. **বন্ধ/merged PR-এর run** (rerun বা বিলম্বিত event): কোনো কাজে আসে না।
3. **head সরেছে কিন্তু** নতুন head-এর run ইতিমধ্যে আছে (যেমন বিলম্বিত/পুনঃপ্রেরিত event)।

এই guard resolve-execution-tier-এ (Heavy-র আগে, trusted main থেকে) চলে:

* PR বন্ধ → এই run cancel।
* live head ≠ এই run-এর head **এবং** live head-এর pull_request run আছে → এই run cancel; সেই run যদি
  `cancelled` হয়ে থাকে (ক্ষেত্র ১-এ আমাদের rerun-ই বাতিল করেছিল) → তাকে rerun করে ফিরিয়ে আনে।
* live head-এর কোনো run নেই → কিছুই নয় (নইলে PR CI-হীন হতো; আগের আচরণ অক্ষত)।
* যেকোনো API ত্রুটি → কিছুই নয় (fail-open: পরীক্ষা চলতে থাকে — কখনো regression নয়, শুধু সাশ্রয় হারায়)।
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

try:
    from pr_ci_runs import pr_runs, runs_path
except ImportError:  # pragma: no cover - package import path
    from .pr_ci_runs import pr_runs, runs_path

Api = Callable[..., Any]
#: বাংলা: আমাদের rerun group-এ ঢোকামাত্র নতুন head-এর run বাতিল হয় — সেই সময়-জানালার বাইরে বাতিল run
#: (যেমন Tier-1 fail-fast নিজেই cancel করেছিল) কখনো ফিরিয়ে আনা নয়।
RESTORE_WINDOW = timedelta(minutes=2)


def _ts(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _cancelled_by_this_run(other: dict, ours: dict) -> bool:
    ended, started = _ts(other.get("updated_at")), _ts(ours.get("run_started_at") or ours.get("created_at"))
    return bool(ended and started) and abs(ended - started) <= RESTORE_WINDOW


def decide(repo: str, pr: int, run_head: str, run_id: int, *, api: Api) -> dict:
    """বাংলা: {"action": keep|cancel|cancel_and_restore, ...} — কোনো write নয় (pure decision)।"""
    live = api(f"repos/{repo}/pulls/{pr}")
    if not isinstance(live, dict) or not live.get("state"):
        return {"action": "keep", "reason": "pr_unknown"}
    if live.get("state") != "open":
        return {"action": "cancel", "reason": "pr_closed"}
    live_head = str((live.get("head") or {}).get("sha") or "")
    if not live_head or live_head == run_head:
        return {"action": "keep", "reason": "current_head"}
    runs = api(runs_path(repo, head_sha=live_head))
    # বাংলা (#2220 ধাপ ৪খ): শুধু PR CI run (dispatch `PR CI #` বা পুরনো pull_request) — `pr_ci_runs` সংজ্ঞা
    current = [r for r in pr_runs(runs, pr, live_head) if int(r.get("id") or 0) != run_id]
    if not current:
        return {"action": "keep", "reason": "live_head_has_no_run", "live_head": live_head}
    newest = current[0]
    if (newest.get("status") == "completed" and newest.get("conclusion") == "cancelled"
            and _cancelled_by_this_run(newest, api(f"repos/{repo}/actions/runs/{run_id}"))):
        return {"action": "cancel_and_restore", "reason": "stale_rerun_cancelled_current",
                "live_head": live_head, "restore_run": newest["id"]}
    return {"action": "cancel", "reason": "superseded", "live_head": live_head}


def apply(repo: str, run_id: int, verdict: dict, *, api: Api) -> dict:
    # বাংলা: আগে বর্তমান head-এর run ফিরিয়ে আনি, তারপর নিজেকে cancel — cancel-এর পর step আর চলে না।
    if verdict["action"] == "cancel_and_restore":
        restored = api("-X", "POST", f"repos/{repo}/actions/runs/{verdict['restore_run']}/rerun", check=False)
        verdict["restored"] = restored is not None
    if verdict["action"] in ("cancel", "cancel_and_restore"):
        api("-X", "POST", f"repos/{repo}/actions/runs/{run_id}/cancel", check=False)
    return verdict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=os.getenv("GITHUB_REPOSITORY", "Supremeai-bd/supremeai"))
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--head-sha", required=True)
    parser.add_argument("--run-id", type=int, required=True)
    args = parser.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from gh_transport import owner_api  # noqa: E402 - standalone sibling import

        verdict = decide(args.repo, args.pr, args.head_sha, args.run_id, api=owner_api)
        if verdict["action"] != "keep":
            print(f"::notice::Superseded run {args.run_id} (PR #{args.pr}, {verdict['reason']}) — "
                  "cancelling before heavy tests.")
        print(json.dumps(apply(args.repo, args.run_id, verdict, api=owner_api)))
    except Exception as exc:  # noqa: BLE001 - fail-open: an evidence error never stops or skips tests
        print(f"::notice::superseded-run guard skipped ({type(exc).__name__}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
