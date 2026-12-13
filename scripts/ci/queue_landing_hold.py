"""বাংলা (#2046): parallel CI-তে সবুজ কিন্তু Rank 1-এর অপেক্ষায় আটকে থাকা PR-এর landing gate জাগানো।

Rank-1 নয় এমন সুস্থ PR আগেভাগে full CI পায়; `Rank-1 Landing Gate` তখন merge আটকে রাখে। PR Rank 1-এ
উঠলে পুরো CI আবার নয় — শুধু gate job rerun (dependent `Merge Verified PR`-সহ); gate এবার live Rank 1
দেখে serialized landing-এ merge করে। `sync_pr_queue_labels.wake_waiting_eligible_prs` এটি ডাকে।

মালিকের নিয়ম (২০২৬-১২-১০): admin Approve বা Rank-1-এ ওঠার পর branch update না হলে full rerun নয়।
একই head-এ full CI সবুজ থাকলে শুধু `PR Landing Decision` job rerun (GitHub তার dependent — Rank-1 gate,
Merge Verified PR, owner hold — নিজেই আবার চালায়); landing নিজেই head/base/merge-revision আবার যাচাই করে
(fail-closed)। Full rerun শুধু তখন, যখন এই head কেবল হালকা WAITING run পেয়েছিল (full CI কখনো চলেনি)।
`owner_approval.approved()` ও `pr-queue-controller.yml` (`queue:rank-1` labeled) দুজনেই `wake_landing` ডাকে।
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess  # nosec B404 - static list-argv gh invocation only
import sys
import time
from pathlib import Path
from typing import Any, Callable

LANDING_GATE_CHECK = "Rank-1 Landing Gate"
LANDING_JOB = "PR Landing Decision"
VERIFY_JOB = "PR Verification"
OWNER_HOLD_CHECK = "Owner Review Hold (out of queue)"
try:
    from pr_ci_runs import dispatch_pr_ci, pr_runs, runs_path
except ImportError:  # pragma: no cover - package import path
    from .pr_ci_runs import dispatch_pr_ci, pr_runs, runs_path

Api = Callable[..., Any]


def held_landing_job(checks: list[dict[str, Any]]) -> tuple[str, str] | None:
    """CI সবুজ কিন্তু Rank 1 না থাকায় landing gate merge আটকেছিল → (run_id, gate job_id)।"""
    by_name = {str(c.get("name") or ""): c for c in checks}
    gate = by_name.get(LANDING_GATE_CHECK) or {}
    verdicts = {name: str((by_name.get(name) or {}).get("conclusion") or "").upper()
                for name in ("PR Verification", "PR Landing Decision", "Merge Verified PR")}
    match = re.search(r"/actions/runs/(\d+)/job/(\d+)", str(gate.get("detailsUrl") or ""))
    if (match and str(gate.get("conclusion") or "").upper() == "SUCCESS"
            and verdicts["PR Verification"] == verdicts["PR Landing Decision"] == "SUCCESS"
            and verdicts["Merge Verified PR"] in {"SKIPPED", "SUCCESS"}):
        return match.group(1), match.group(2)
    return None


def owner_released_landing(checks: list[dict[str, Any]]) -> tuple[str, str] | None:
    """CI সবুজ, landing OWNER_REVIEW দিয়ে hold করেছিল, owner এখন Approve করেছেন → (run_id, landing job_id)।

    বাংলা (মালিকের নিয়ম, ২০২৬-১২-১০): pass করা PR admin approval বা rank-এর অপেক্ষায় থাকলে Rank 1 না হওয়া
    পর্যন্ত কোনো rerun নয়; Rank 1-এ উঠলে শুধু landing (approval আবার পড়তে হবে — তাই gate নয়, landing)।
    caller (Rank-1 waker) hold-লেবেলযুক্ত PR আগেই বাদ দেয়, তাই এখানে পৌঁছানো মানে hold উঠে গেছে।
    """
    by_name = {str(c.get("name") or ""): c for c in checks}
    verdict = {name: str((by_name.get(name) or {}).get("conclusion") or "").upper()
               for name in (VERIFY_JOB, LANDING_JOB, OWNER_HOLD_CHECK, "Merge Verified PR")}
    match = re.search(r"/actions/runs/(\d+)/job/(\d+)", str((by_name.get(LANDING_JOB) or {}).get("detailsUrl") or ""))
    if (match and verdict[VERIFY_JOB] == verdict[LANDING_JOB] == verdict[OWNER_HOLD_CHECK] == "SUCCESS"
            and verdict["Merge Verified PR"] in {"SKIPPED", ""}):
        return match.group(1), match.group(2)
    return None


def rerun_held_landing(repo: str, pr_num: int, checks: list[dict[str, Any]], dry: bool) -> bool:
    """আটকে থাকা gate job (বা owner-approved landing) থাকলে শুধু সেটাই rerun করে True; নইলে False।"""
    held = held_landing_job(checks) or owner_released_landing(checks)
    if not held:
        return False
    run_id, job_id = held
    if not dry:
        subprocess.check_call(  # nosec B603 B607 - static list-argv gh invocation, shell=False
            # বাংলা (২০২৬-১২-১০): `gh run rerun <run> --job <id>` gh-তে অবৈধ ("specify only one of <run-id> or
            # --job") — আগে প্রতিটি gate/landing wake নীরবে ব্যর্থ হয়ে full rerun-এ পড়ত। job id-ই যথেষ্ট।
            ["gh", "run", "rerun", "--job", job_id, "--repo", f"Supremeai-bd/{repo}"],
            stdout=subprocess.DEVNULL, timeout=20,
        )
    print(f"::notice::Auto-wake: Rank-1 PR {repo}#{pr_num} (run {run_id}) সবুজ ছিল — landing gate rerun → merge।")
    return True


def landing_rerun_plan(jobs: list[dict[str, Any]]) -> tuple[str, int | None]:
    """Pure: একই head-এর সর্বশেষ pull_request run-এর jobs → ("job", landing id) | ("run", None) | ("none", None)।

    বাংলা: ("job") = full CI (PR Verification) এই head-এ আগেই সবুজ — শুধু landing; ("run") = head শুধু
    WAITING run পেয়েছিল (verification/landing skipped) — full CI সত্যিই দরকার; ("none") = verification লাল
    বা অসম্পূর্ণ — approval/promotion CI ঠিক করে না, তাই অন্ধ rerun নয়।
    """
    by_name = {str(j.get("name") or ""): j for j in jobs if isinstance(j, dict)}
    landing, verify = by_name.get(LANDING_JOB), by_name.get(VERIFY_JOB) or {}
    # বাংলা: admin-held light run-এ PR Verification job তৈরি-ই হয় না (queue_eligible=false); approval-এর পরে
    # এটাকে "CI লাল" ধরে বসে থাকলে PR ঝুলে থাকে। verification না থাকলে full run দরকার।
    if not verify:
        return "run", None
    if not landing or landing.get("status") != "completed" or verify.get("status", "completed") != "completed":
        return "none", None
    verdict, landed = verify.get("conclusion"), landing.get("conclusion")
    if verdict == "success" and landed != "skipped" and isinstance(landing.get("id"), int):
        return "job", landing["id"]
    if verdict == "skipped" or (verdict == "success" and landed == "skipped"):
        return "run", None
    return "none", None


def _landing_finished(repo: str, run_id: Any, api: Api) -> bool:
    """বাংলা: run চলমান কিন্তু landing শেষ — বাকি শুধু লেজের job (owner hold / warning-summary)।"""
    jobs = (api(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", check=False) or {}).get("jobs") or []
    return any(j.get("name") == LANDING_JOB and j.get("status") == "completed" for j in jobs if isinstance(j, dict))


def wake_landing(repo: str, head_sha: str, *, api: Api, wait_s: float = 0, poll_s: float = 10,
                 sleep: Callable[[float], None] | None = None, clock: Callable[[], float] | None = None,
                 refuse_failed: bool = False, base_current: bool = True, pr_number: int | None = None) -> str:
    """একই head-এর সর্বশেষ PR CI run (dispatch বা pull_request) জাগাও — না থাকলে dispatch → action string (কখনো merge নয়)।

    বাংলা: run চলমান থাকলে GitHub job rerun প্রত্যাখ্যান করে (owner hold-এর পরে warning-summary তখনো
    চলে — #2050-এ approve এই কারণেই `await_next_ci`-তে পড়ে কিছুই করেনি)। তাই `wait_s` পর্যন্ত শেষ হওয়ার
    অপেক্ষা। base বর্তমান না হলে landing-only rerun-এর মানে নেই (landing `pr_base_changed` দেবে) — তখন
    আগের মতোই পুরো run (Rank-1 waker নতুন base-এ update করবে)।
    """
    found = pr_runs(api(runs_path(repo, head_sha=head_sha), check=False), pr_number, head_sha)
    run = found[0] if found else None
    if not run:
        # বাংলা (#2220 ধাপ ৪খ): non-Rank-1 head আর WAITING run পায় না — Rank-1 label-এর মুহূর্তেই dispatch
        if pr_number is None:
            return "no_run"
        return dispatch_pr_ci(repo, pr_number, api=api, expected_head=head_sha)
    sleep, clock = sleep or time.sleep, clock or time.monotonic
    deadline = clock() + wait_s
    if run.get("status") != "completed" and not _landing_finished(repo, run["id"], api):
        return "running"  # বাংলা: আসল CI এখনো চলছে — সেই run নিজেই landing পর্যন্ত যাবে; lock আটকে রাখা নয়
    waited = False
    while run.get("status") != "completed":
        if clock() >= deadline:
            return "running"
        sleep(poll_s)
        waited = True
        run = api(f"repos/{repo}/actions/runs/{run['id']}", check=False) or run
    if waited and pr_number is not None:
        # বাংলা (step-0): অপেক্ষার মাঝে নতুন push হলে পুরনো head-এর rerun একই concurrency group-এ নতুন head-এর
        # run বাতিল করত — তাই rerun-এর ঠিক আগে live head আবার যাচাই।
        live = ((api(f"repos/{repo}/pulls/{pr_number}", check=False) or {}).get("head") or {}).get("sha")
        if live != head_sha:
            return "head_moved"
    if refuse_failed and run.get("conclusion") == "failure":
        return "ci_red"  # বাংলা (#2024): নতুন commit/approval ছাড়া লাল run-এর auto-rerun loop নয়
    jobs = (api(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100", check=False) or {}).get("jobs") or []
    plan, job_id = landing_rerun_plan(jobs)
    if plan == "job" and base_current:
        done = api("-X", "POST", f"repos/{repo}/actions/jobs/{job_id}/rerun", check=False)
        return "rerun_landing" if done is not None else "rerun_refused"
    if plan == "none":
        return "ci_not_green"
    if not base_current:
        # বাংলা (২০২৬-১২-১০, #2061 প্রমাণ): পুরনো run-এর rerun পুরনো event payload (পুরনো base) নিয়েই চলে →
        # guardian `pr_base_changed` নিশ্চিত লাল, ১২টি job নষ্ট। base সরলে একমাত্র অর্থবহ কাজ update-branch:
        # নতুন head → নতুন run, আর base-refresh reuse disjoint হলে Heavy/CodeQL আবার চলে না।
        if pr_number is None:
            return "base_stale"
        done = api("-X", "PUT", f"repos/{repo}/pulls/{pr_number}/update-branch", check=False,
                   payload={"expected_head_sha": head_sha})
        return "update_branch" if done is not None else "update_refused"
    done = api("-X", "POST", f"repos/{repo}/actions/runs/{run['id']}/rerun", check=False)
    return "rerun_full" if done is not None else "rerun_refused"


#: বাংলা: owner hold-দেওয়া run-এর লেজ সাধারণত <১ মিনিট; labeled-wake job timeout ৫ মিনিট।
TRAILING_JOBS_WAIT_S = 150


def main(argv: list[str] | None = None) -> int:
    """বাংলা: `queue:rank-1` labeled wake — একই head-এ সবুজ full CI থাকলে শুধু landing, নইলে আগের পথ।"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--head-sha", required=True)
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[0-9a-f]{40}", args.head_sha):
        parser.error("--head-sha must be a full SHA")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from gh_transport import owner_api  # noqa: E402 - standalone sibling import

    pr = owner_api(f"repos/{args.repo}/pulls/{args.pr}", check=False) or {}
    main_sha = ((owner_api(f"repos/{args.repo}/git/ref/heads/main", check=False) or {}).get("object") or {}).get("sha")
    if (pr.get("head") or {}).get("sha") != args.head_sha:
        print(f"PR #{args.pr} head moved since the label event — the new push runs its own CI.")
        return 0
    base_current = bool(main_sha) and (pr.get("base") or {}).get("sha") == main_sha and pr.get("mergeable_state") != "behind"
    action = wake_landing(args.repo, args.head_sha, api=owner_api, refuse_failed=True, base_current=base_current,
                          wait_s=TRAILING_JOBS_WAIT_S, pr_number=args.pr)
    print(json.dumps({"pr": args.pr, "action": action, "base_current": base_current}))
    if action in {"no_run", "dispatch_refused"} or action.startswith("skip:"):
        print(f"::warning::No PR CI run on {args.head_sha} for PR #{args.pr} and dispatch was not possible "
              f"({action}) — the next queue wake retries.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
