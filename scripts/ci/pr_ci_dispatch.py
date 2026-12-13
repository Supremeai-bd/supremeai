#!/usr/bin/env python3
"""PR event → queue triage → dispatch unified CI only where it is needed (#2220 phase 4).

বাংলা — `unified-pipeline.yml`-এ আর `pull_request` trigger নেই। আগে প্রতিটি PR event-এ পুরো pipeline শুরু হতো আর
non-Rank-1 PR-এ resolve-tier হালকা WAITING কাজ (recovery label সাফ, admin precheck, queue/label sync) করে বাকি
~৩০টি job skip করত। এখন সেই হালকা কাজ এই একটি ছোট job-এ (`pr-queue-events.yml`), আর unified CI dispatch হয় শুধু:

  * queue verdict 0 (Rank-1) বা 3 (Rank-2 pre-run, `--parallel-ci`) → পুরো CI;
  * admin-hold PR → dispatched run-এ শুধু 🤖 AI review (resolve-tier-এর precheck একই head-এ hold দেখে heavy চালায় না);
  * `hold:ci-failed` PR-এর fix push (ম্যাপ-করা failed job আছে) → শুধু সেই job-গুলোর recovery run।

verdict 1 (WAITING) = কিছুই নয় — নিজের পালা এলে queue wake (main push/approval/rank-2) dispatch করে।
অজানা/ত্রুটি (verdict 2+) = exit সেই code (fail-closed; অনুমান করে CI বা merge নয়)।
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess  # nosec B404 - static argv to trusted-main scripts only
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from pr_ci_runs import dispatch_pr_ci
from pr_recovery_gate import resolve_recovery_jobs

Runner = Callable[[list[str]], int]
DISPATCH_VERDICTS = {0, 3}


def _run(cmd: list[str]) -> int:
    return subprocess.call(cmd, timeout=240)  # nosec B603 - list argv, shell=False, trusted-main scripts


def queue_verdict(repo: str, number: int, *, parallel: bool, run: Runner = _run) -> int:
    """বাংলা: resolve-tier-এর আগের queue-check হুবহু (verdict → label sync → follower drain/wake)।"""
    name = repo.split("/", 1)[-1]
    cmd = [sys.executable, str(HERE / "sync_pr_queue_labels.py"), "--live-queue", "--labels-repo", name,
           *(["--parallel-ci"] if parallel else []), "--consolidate", "--check-pr", str(number),
           "--repo", name, "--sync-after-check"]
    return run(cmd)


def recovery_mode(repo: str, number: int, *, api: Any) -> bool:
    """বাংলা: `hold:ci-failed` PR-এর fix push — আগে ফেইল করা (ম্যাপ-করা) job থাকলে শুধু সেগুলোর recovery run।

    resolve-tier-এর আগের ক্রম হুবহু: recovery gate আগে, তারপর label সাফ। gate নিজেই ত্রুটিতে False দেয় (নিরাপদ
    দিক = পুরো CI-র জন্য queue)। dispatched run-এর recovery-gate step (`pr_action == dispatch`) একই সিদ্ধান্ত আবার নেয়।
    """
    pr = api(f"repos/{repo}/pulls/{number}", check=False) or {}
    labels = {str(item.get("name") or "") for item in pr.get("labels") or [] if isinstance(item, dict)}
    branch = str((pr.get("head") or {}).get("ref") or "")
    return bool(resolve_recovery_jobs(repo, branch, labels, api=api).get("recovery_mode"))


def other_ranked_pr_exists(repo: str, number: int, *, api: Any) -> int | None:
    """বাংলা: নতুন PR open হলে — অন্য কোনো open PR-এর queue:rank-* থাকলে সেই PR নম্বর ফেরত।"""
    pulls = api(f"repos/{repo}/pulls?state=open&per_page=100", check=False) or []
    for pr in pulls if isinstance(pulls, list) else []:
        if not isinstance(pr, dict) or int(pr.get("number") or 0) == number:
            continue
        for item in pr.get("labels") or []:
            if str(item.get("name") or "").startswith("queue:rank-"):
                return int(pr.get("number") or 0)
    return None


def merge_conflict_with_main(repo: str, number: int, *, api: Any) -> bool | None:
    """Fast PR-open check: True=conflict with base/main, False=clean, None=unknown (GitHub not computed)."""
    pr = api(f"repos/{repo}/pulls/{number}", check=False) or {}
    if not isinstance(pr, dict):
        return None
    mergeable = pr.get("mergeable")
    state = str(pr.get("mergeable_state") or "").lower()
    if mergeable is False or state == "dirty":
        return True
    if mergeable is True and state not in {"unknown", ""}:
        return False
    return None


def base_sync_only(repo: str, number: int, before: str, head_sha: str, *, api: Any) -> bool:
    """বাংলা (২০২৬-১২-১২, owner: "fix না হওয়া PR আবার auto rank-এ আসে"): এই push কি শুধু base-sync?

    update-branch/heal/"Update branch" বোতাম = merge commit, যার প্রথম parent আগের head (`before`) আর বাকি
    parent-রা base branch-এরই অংশ — PR-এর নিজের কোড বদলায়নি। #2233/#2225-এ ঠিক এটাই হয়েছিল: bot merge-main
    push-এর synchronize-এ hold:ci-failed মুছে লাল PR আবার rank পেল। অজানা/পড়া-ব্যর্থতা = False (আগের আচরণ:
    author push ধরে hold সাফ) — নাহলে আসল fix push-এর PR চিরকাল আটকে যেত।"""
    if not re.fullmatch(r"[0-9a-f]{40}", before or "") or not re.fullmatch(r"[0-9a-f]{40}", head_sha or ""):
        return False
    commit = api(f"repos/{repo}/commits/{head_sha}", check=False) or {}
    parents = [str(p.get("sha") or "") for p in commit.get("parents") or [] if isinstance(p, dict)]
    if len(parents) < 2 or parents[0] != before:
        return False
    base = str(((api(f"repos/{repo}/pulls/{number}", check=False) or {}).get("base") or {}).get("ref") or "")
    if not base:
        return False
    for sha in parents[1:]:
        cmp = api(f"repos/{repo}/compare/{sha}...{quote(base, safe='')}", check=False) or {}
        if cmp.get("status") not in {"identical", "ahead"}:  # বাংলা: base ⊇ parent নয় = অন্য কিছু merge হয়েছে
            return False
    return True


def triage(repo: str, number: int, head_sha: str, action: str, *, api: Any, precheck: Callable[..., dict],
           parallel: bool = False, run: Runner = _run, dry: bool = False, before: str = "") -> dict:
    # বাংলা: নতুন PR open হলে দ্রুত চেক (2-3s): main/base conflict + admin approval।
    # clean হলে queue-তে rank পাবে (rank-1 না থাকলে rank-2 base), full CI rank-1 এ একবারই চলবে।
    conflict_main: bool | None = None
    if action == "opened":
        # Fast 2-3s open checks: conflict with main/base, admin-approval need.
        conflict_main = merge_conflict_with_main(repo, number, api=api)
    try:
        held = bool(precheck(repo, number).get("held"))
    except Exception as exc:
        return {"pr": number, "held": None, "verdict": None, "action": "error", "detail": type(exc).__name__}
    if action == "opened" and conflict_main is True:
        # Main/base conflict is a hard block; do not dispatch CI until resolved.
        return {"pr": number, "held": held, "verdict": None, "reason": "merge_conflict_with_main", "action": "blocked", "conflict_main": True}
    verdict: int | None = None
    if held:
        reason = "admin_hold"  # বাংলা: dispatched run শুধু 🤖 AI review চালায় (resolve-tier একই hold দেখে)
    elif action == "synchronize" and recovery_mode(repo, number, api=api):
        # বাংলা: base-sync push (update-branch) fix নয় — শুধু conflict hold পুনর্যাচাই পায়, hold:ci-failed/needs-fix থাকে।
        # কিন্তু আসল fix push-এ recovery-mode deadlock হতে পারে (guardian-preflight skip → selected job skip → hold থাকে)।
        # তাই base-sync ছাড়া fix push-এ recovery label সাফ করে সাধারণ full queue-path-এ ফিরি।
        conflict_only = base_sync_only(repo, number, before, head_sha, api=api)
        if conflict_only:
            reason = "recovery"
        else:
            run([sys.executable, str(HERE / "sync_pr_queue_labels.py"), "--clear-recovery-labels", str(number),
                 "--repo", repo.split("/", 1)[-1]])
            verdict = queue_verdict(repo, number, parallel=parallel, run=run)
            reason = {0: "rank1", 3: "rank2_prerun", 1: "waiting"}.get(verdict, "error")
    else:
        if action == "synchronize":
            # বাংলা (PR অটোমেশন ধাপ ২): fix push-এ পুরোনো recovery hold সরে — আগে resolve-tier করত
            # বাংলা (২০২৬-১২-১২): base-sync push (update-branch) fix নয় — শুধু conflict hold পুনর্যাচাই পায়,
            # hold:ci-failed/needs-fix থাকে (fix ছাড়া লাল PR rank-এ ফেরে না)।
            conflict_only = base_sync_only(repo, number, before, head_sha, api=api)
            run([sys.executable, str(HERE / "sync_pr_queue_labels.py"), "--clear-recovery-labels", str(number),
                 "--repo", repo.split("/", 1)[-1], *(["--conflict-only"] if conflict_only else [])])
        verdict = queue_verdict(repo, number, parallel=parallel, run=run)
        reason = {0: "rank1", 3: "rank2_prerun", 1: "waiting"}.get(verdict, "error")
    if reason in {"waiting", "error"}:
        return {"pr": number, "held": held, "verdict": verdict, "reason": reason, "action": reason}
    action_taken = dispatch_pr_ci(repo, number, api=api, expected_head=head_sha, dry=dry)
    return {"pr": number, "held": held, "verdict": verdict, "reason": reason, "action": action_taken}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--head-sha", required=True)
    parser.add_argument("--action", default="")
    parser.add_argument("--before", default="", help="synchronize-এর আগের head (base-sync শনাক্তকরণ)")
    args = parser.parse_args(argv)
    from gh_transport import owner_api
    from owner_approval import precheck

    parallel = os.environ.get("QUEUE_PARALLEL_CI", "off") == "on"  # default off: full CI only at Rank-1 (runtime-saving)
    result = triage(args.repo, args.pr, args.head_sha, args.action, api=owner_api, precheck=precheck,
                    parallel=parallel, before=args.before)
    print(json.dumps(result))
    if result["action"] == "error":
        print(f"::error::PR #{args.pr}: queue evidence unavailable (verdict {result['verdict']}) — no CI dispatched.")
        return int(result["verdict"] or 1)
    if result["action"] not in {"dispatched", "waiting"}:
        print(f"::warning::PR #{args.pr}: CI not dispatched ({result['action']}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
