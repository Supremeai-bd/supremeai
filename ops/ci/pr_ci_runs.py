#!/usr/bin/env python3
"""PR CI runs after #2220 phase 4: one definition of "a PR's unified-pipeline run" + Rank-1 dispatch.

বাংলা — ধাপ ৪খ-এ `unified-pipeline.yml`-এর `pull_request` trigger নেই। PR-এর CI এখন PR branch-এ PR-mode
`workflow_dispatch` (`pr_number` + `pr_head_sha`), যার run-name `PR CI #<n> · <head>`। আগে প্রতিটি script নিজে
`event=pull_request` দিয়ে run খুঁজত — dispatch run তাদের চোখে অদৃশ্য হতো (wake/reuse/landing/superseded)।
এখন সবাই এখানকার একই সংজ্ঞা নেয়:

  * `is_pr_run(run)` — পুরনো `pull_request` run (rollout ও ইতিহাস) অথবা `PR CI #` নামের dispatch run।
  * `runs_path(...)` — event filter ছাড়া query (client-side `is_pr_run` filter), তাই দুই ধরনই আসে।
  * `dispatch_pr_ci(...)` — live PR open + একই repo + draft নয় + head অপরিবর্তিত হলে তবেই dispatch।
  * `tested_base(...)` — dispatch run-এর `pull_requests` খালি; `pr_run_context` resolve-tier-এ যে
    `PR CI context … base=<sha>` notice লেখে (merge commit-এর প্রথম parent), সেটাই প্রমাণ।
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable
from urllib.parse import quote

Api = Callable[..., Any]

WORKFLOW = "unified-pipeline.yml"
RUN_NAME_PREFIX = "PR CI #"
CONTEXT_TITLE = "PR CI context"
TIER_JOB_PREFIX = "Tier 1: 4-Level Runner Hierarchy Preflight"
_TITLE_RE = re.compile(r"^PR CI #(\d+) · ([0-9a-f]{40})$")
_BASE_RE = re.compile(r"\bpr=(\d+) head=([0-9a-f]{40}) base=([0-9a-f]{40})\b")


def run_name(number: int | str, head_sha: str) -> str:
    """বাংলা: workflow-এর `run-name`-এর হুবহু Python রূপ (test দিয়ে বাঁধা)।"""
    return f"{RUN_NAME_PREFIX}{number} · {head_sha}"


def dispatch_pr_number(run: dict) -> int | None:
    """বাংলা: PR-mode dispatch run হলে PR নম্বর — নাম আর head দুটোই মিলতে হবে (হাতে-চালানো dispatch নয়)।"""
    if run.get("event") != "workflow_dispatch":
        return None
    match = _TITLE_RE.match(str(run.get("display_title") or run.get("name") or ""))
    if not match or match.group(2) != run.get("head_sha"):
        return None
    return int(match.group(1))


def is_pr_run(run: dict, number: int | None = None) -> bool:
    if not isinstance(run, dict):
        return False
    if run.get("event") == "pull_request":
        if number is None:
            return True
        prs = run.get("pull_requests") or []
        return not prs or any(int(p.get("number") or 0) == number for p in prs if isinstance(p, dict))
    found = dispatch_pr_number(run)
    return found is not None and (number is None or found == number)


def runs_path(repo: str, *, head_sha: str | None = None, branch: str | None = None,
              status: str | None = None, per_page: int = 10) -> str:
    query = [f"head_sha={head_sha}"] if head_sha else []
    if branch:
        query.append(f"branch={quote(branch, safe='')}")
    if status:
        query.append(f"status={status}")
    query.append(f"per_page={per_page}")
    return f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?" + "&".join(query)


def pr_runs(payload: Any, number: int | None = None, head_sha: str | None = None) -> list[dict]:
    """বাংলা: API response → শুধু PR CI run (নতুন থেকে পুরনো), ঐচ্ছিকভাবে একটি PR/head-এর।"""
    runs = (payload or {}).get("workflow_runs") if isinstance(payload, dict) else None
    return [r for r in runs or [] if is_pr_run(r, number) and (head_sha is None or r.get("head_sha") == head_sha)]


def latest_pr_run(repo: str, head_sha: str, *, api: Api, number: int | None = None) -> dict | None:
    found = pr_runs(api(runs_path(repo, head_sha=head_sha)), number, head_sha)
    return found[0] if found else None


def dispatch_check_rows(repo: str, number: int, head_sha: str, *, api: Api) -> list[dict]:
    """বাংলা (#2220 ধাপ ৪খ-এর ফাঁক): `workflow_dispatch` run-এর job GitHub-এর PR `statusCheckRollup`-এ আসে না
    (২০২৬-১২-১২ মাপা: #2225-এর Tier-1 তিনবার লাল, rollup-এ শুধু queue-event check) — queue লাল দেখত না, লাল
    PR Rank 1-এ আটকে থাকত, wake প্রতিবার `PR Verification` না পেয়ে পুরো rerun করত। এখানে head-এর সর্বশেষ PR CI
    dispatch run-এর job-গুলো rollup-এর CheckRun আকারে (name/status/conclusion/detailsUrl) ফেরে। pull_request run
    আগে থেকেই rollup-এ, তাই শুধু dispatch।"""
    run = latest_pr_run(repo, head_sha, api=api, number=number)
    if not run or run.get("event") != "workflow_dispatch":
        return []
    jobs = (api(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100") or {}).get("jobs") or []
    return [{"name": str(j.get("name") or ""), "status": str(j.get("status") or "").upper(),
             "conclusion": str(j.get("conclusion") or "").upper(), "detailsUrl": str(j.get("html_url") or "")}
            for j in jobs if isinstance(j, dict)]


def dispatch_pr_ci(repo: str, number: int, *, api: Api, expected_head: str | None = None, dry: bool = False) -> str:
    """বাংলা: এই PR-এর head-এ PR-mode unified run চালাও → action string। কখনো merge নয়।"""
    pr = api(f"repos/{repo}/pulls/{number}", check=False) or {}
    head = pr.get("head") or {}
    sha, ref = str(head.get("sha") or ""), str(head.get("ref") or "")
    if pr.get("state") != "open" or pr.get("draft") is not False:
        return "skip:not_open_or_draft"
    if str((head.get("repo") or {}).get("full_name") or "").lower() != repo.lower():
        return "skip:fork"  # বাংলা: fork branch-এ dispatch অসম্ভব; queue-ও শুধু একই-repo PR land করে
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or not ref or (expected_head and expected_head != sha):
        return "skip:head_moved"
    # বাংলা (dedupe): একই PR+head-এর run ইতিমধ্যে queued/in_progress থাকলে দ্বিতীয় dispatch নয় (repeat-run waste কম)।
    existing = pr_runs(api(runs_path(repo, head_sha=sha), check=False), number, sha)
    if any(str(r.get("status") or "") in {"queued", "in_progress", "pending", "waiting", "requested"} for r in existing):
        return "skip:already_running"
    if dry:
        return "dry:dispatch"
    done = api("-X", "POST", f"repos/{repo}/actions/workflows/{WORKFLOW}/dispatches", check=False,
               payload={"ref": ref, "inputs": {"pr_number": str(number), "pr_head_sha": sha}})
    return "dispatched" if done is not None else "dispatch_refused"


def wake_pr_ci(repo: str, number: int, head_sha: str, *, api: Api, dry: bool = False) -> str:
    """বাংলা: head-এর সর্বশেষ PR run শেষ হয়ে থাকলে পুরো rerun, run-ই না থাকলে dispatch।"""
    run = latest_pr_run(repo, head_sha, api=api, number=number)
    if run is None:
        return dispatch_pr_ci(repo, number, api=api, expected_head=head_sha, dry=dry)
    if run.get("status") != "completed":
        return "running"
    if dry:
        return "dry:rerun"
    done = api("-X", "POST", f"repos/{repo}/actions/runs/{run['id']}/rerun", check=False)
    return "rerun_full" if done is not None else "rerun_refused"


FULL_LANE_JOB = "PR Battery Coverage Gate (combined)"


def green_pr_ci(repo: str, number: int, head_sha: str, *, api: Api) -> bool:
    """বাংলা (২০২৬-১২-১২, owner: "fix না হওয়া PR আবার auto rank-এ আসে"): `hold:ci-failed` ছাড়ার একমাত্র প্রমাণ —
    **এই head-এর** সর্বশেষ PR CI run সম্পূর্ণ, সবুজ, আর তার ভারী-লেন কভারেজ-গেট job success।
    বাংলা (fix(ci) #3169 Phase-1): আগে মৃত `PR Verification` জব-নাম খুঁজত (অবসরপ্রাপ্ত lane-এর — কখনোই মিলত
    না) → green কখনো সত্য হতো না → `hold:ci-failed` অটো-হোল্ড আটো-রিলিজ হতো না (লাইভ প্রমাণ: #3159, #3168)।
    এখন `PR Battery Coverage Gate (combined)` success = ভারী লেন-সহ পূর্ণ সবুজ CI-র প্রমাণ। আগে hold-এর স্মৃতি ছিল
    শুধু বর্তমান head-এর rollup: bot update-branch (merge main) নতুন head বানালে সেখানে কোনো লাল check নেই → fix
    ছাড়াই PR "সুস্থ" → rank → full CI → আবার লাল। CI-ই না চলা, light-lane/AI-review-only run (কভারেজ-গেট skipped)
    বা পড়া-ব্যর্থতা = প্রমাণ নেই (False)।"""
    run = latest_pr_run(repo, head_sha, api=api, number=number)
    if not run or run.get("status") != "completed" or run.get("conclusion") != "success":
        return False
    jobs = (api(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100") or {}).get("jobs") or []
    return any(isinstance(j, dict) and j.get("name") == FULL_LANE_JOB and j.get("conclusion") == "success" for j in jobs)


def dispatch_after_update(repo: str, number: int, old_head: str, *, api: Api, sleep: Callable[[float], None],
                          polls: int = 8) -> str:
    """বাংলা (২০২৬-১২-১২ মাপা, #2236): queue Rank-1 branch update করলে (update-branch) নতুন head-এ CI নিশ্চিত করো।

    GITHUB_TOKEN-এর push কোনো workflow চালায় না, আর github-actions[bot]-এর synchronize-এ `PR Queue Events`
    `action_required`-এ আটকে যায় — #2236-এর সবুজ run-এর মাঝখানে update হয়ে নতুন head-এ কোনো CI-ই হয়নি, PR
    কারণ ছাড়াই Rank 1-এ বসে ছিল। এখন updater নিজেই নতুন head দেখামাত্র (head বদলের অপেক্ষা, সর্বোচ্চ `polls`)
    PR-mode dispatch করে; সেই head-এ আগে থেকেই PR CI run থাকলে কিছু নয় (দ্বিগুণ নয়)। একই PR-এর পুরনো run
    workflow concurrency-তে (`cancel-in-progress`) বাতিল হয় — বাসি head-এর merge job আর লাল হয় না।"""
    head = ""
    for attempt in range(max(1, polls)):
        pr = api(f"repos/{repo}/pulls/{number}", check=False) or {}
        head = str((pr.get("head") or {}).get("sha") or "")
        if head and head != old_head:
            break
        if attempt + 1 < polls:
            sleep(3)
    if not head or head == old_head:
        return "skip:head_unchanged"
    if latest_pr_run(repo, head, api=api, number=number) is not None:
        return "skip:already_running"
    return dispatch_pr_ci(repo, number, api=api, expected_head=head)


def context_notice(number: str, head: str, base: str, merge: str) -> str:
    return f"::notice title={CONTEXT_TITLE}::pr={number} head={head} base={base} merge={merge}"


def tested_base(repo: str, run: dict, jobs: list[dict], number: int, *, api: Api) -> str | None:
    """বাংলা: run কোন base-এর বিপরীতে PR পরীক্ষা করেছিল — pull_request হলে payload, dispatch হলে notice।"""
    for item in run.get("pull_requests") or []:
        if int(item.get("number") or 0) == number and (item.get("base") or {}).get("sha"):
            return str(item["base"]["sha"])
    if dispatch_pr_number(run) != number:
        return None
    tier = next((j for j in jobs if str(j.get("name") or "").startswith(TIER_JOB_PREFIX)), None)
    if not tier or not tier.get("id"):
        return None
    for note in api(f"repos/{repo}/check-runs/{tier['id']}/annotations?per_page=50") or []:
        match = _BASE_RE.search(str(note.get("message") or ""))
        if match and int(match.group(1)) == number and match.group(2) == run.get("head_sha"):
            return match.group(3)
    return None


def main(argv: list[str] | None = None) -> int:
    """বাংলা: `--after-update <pr> --old-head <sha>` — workflow-এর update-branch step-এর পরে।"""
    import argparse
    import time

    parser = argparse.ArgumentParser(description="Ensure PR CI on the new head after a queue branch update")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--after-update", type=int, required=True, dest="pr")
    parser.add_argument("--old-head", required=True)
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args(argv)
    from gh_transport import owner_api

    result = dispatch_after_update(args.repo, args.pr, args.old_head, api=owner_api, sleep=time.sleep)
    if args.json:
        print(json.dumps({"repo": args.repo, "pr": args.pr, "old_head": args.old_head,
                          "result": result}, ensure_ascii=False, indent=2))
    else:
        print(f"PR #{args.pr} after update: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
