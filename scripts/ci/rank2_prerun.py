#!/usr/bin/env python3
"""Rank-2 pre-run (#2220 phase 3): start the next PR's full CI while Rank-1 is in flight.

বাংলা — আগে Rank-1 merge হওয়ার পরেই Rank-2-এর পুরো CI (~১১–১৩ মিনিট) শুরু হতো, তাই queue এক PR করে এগোত।
এখন queue-advance (main push → নতুন Rank-1-এর full CI শুরুর মুহূর্ত) Rank-2-কেও জাগায়:

  * Rank-2-এর head main-এর পেছনে → REST update-branch (PAT push → নতুন synchronize run, বর্তমান main-এ);
  * নইলে head-এর সর্বশেষ WAITING PR CI run (`pr_ci_runs` সংজ্ঞা: `PR CI #` dispatch বা পুরনো `pull_request` run) পুরো
    rerun (live queue-check এবার PARALLEL দেয়); run-ই না থাকলে PR-mode dispatch।

Rank-2-এর merge তখনো শুধু Rank 1-এ (Rank-1 Landing Gate) — এখানে কোনো merge নেই। Rank-1 land করলে main-push
auto-update Rank-2-এর branch update করে; `base_refresh_reuse.decide()` PR-এর diff হুবহু এক আর Δmain disjoint
দেখলে Heavy battery + CodeQL-এর প্রমাণ বহাল রাখে, শুধু সস্তা Tier-1 gate চলে, তারপর landing guard নিজে আবার
যাচাই করে merge। মিথস্ক্রিয়া/প্রমাণ-ঘাটতি হলে আগের মতোই full CI (fail-closed)।

Idempotent: head-এ run চলমান, আগেই full CI সবুজ, বা লাল — কিছুই নয়। কোনো ব্যর্থতা queue থামায় না।
"""
from __future__ import annotations

from typing import Any, Callable

try:
    from pr_ci_runs import dispatch_pr_ci, pr_runs, runs_path
except ImportError:  # pragma: no cover - package import path
    from .pr_ci_runs import dispatch_pr_ci, pr_runs, runs_path

Api = Callable[..., Any]

VERIFY_JOB = "PR Verification"
RED = {"failure", "timed_out", "startup_failure"}


def _owner_api() -> Api:
    """বাংলা: trusted-main sibling transport (script ও package — দুই import পথেই)।"""
    try:
        from gh_transport import owner_api
    except ImportError:
        from .gh_transport import owner_api
    return owner_api


def prerun_plan(pr: dict, run: dict | None, jobs: list[dict], behind_by: Any) -> str:
    """Pure: Rank-2-এর live অবস্থা → "update_branch" | "rerun" | "skip:<কারণ>"।"""
    if pr.get("state") != "open" or pr.get("draft") is not False:
        return "skip:not_open_or_draft"
    if run is not None and run.get("status") != "completed":
        return "skip:running"
    verdicts = {str(j.get("conclusion") or "") for j in jobs if j.get("name") == VERIFY_JOB}
    if "success" in verdicts:
        return "skip:already_verified"
    if verdicts & RED or (run is not None and run.get("conclusion") in RED):
        return "skip:ci_red"  # বাংলা: লাল run-এর অন্ধ rerun নয় — নতুন commit লাগবে
    if not isinstance(behind_by, int) or behind_by < 0:
        return "skip:evidence_unavailable"
    if behind_by > 0:
        return "update_branch"  # বাংলা: পুরনো base-এর run-এর rerun guardian `pr_base_changed`-এ লাল হতো
    return "rerun" if run is not None else "dispatch"  # বাংলা (#2220 ধাপ ৪খ): WAITING run আর হয় না


def prerun_rank2(repo: str, number: int, *, api: Api | None = None, dry: bool = False) -> str:
    """Rank-2 PR-কে full CI-তে জাগাও → action string। কখনো merge নয়; ব্যর্থতায় শুধু skip/refused।"""
    try:
        api = api or _owner_api()
        pr = api(f"repos/{repo}/pulls/{number}", check=False) or {}
        head = str((pr.get("head") or {}).get("sha") or "")
        if not head:
            return "skip:evidence_unavailable"
        found = pr_runs(api(runs_path(repo, head_sha=head), check=False), number, head)
        run = found[0] if found else None
        jobs = []
        if run is not None:
            jobs = (api(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100", check=False) or {}).get("jobs") or []
        compare = api(f"repos/{repo}/compare/main...{head}", check=False) or {}
        plan = prerun_plan(pr, run, jobs, compare.get("behind_by"))
        if dry:
            return f"dry:{plan}"
        if plan.startswith("skip:"):
            return plan
        if plan == "dispatch":
            return dispatch_pr_ci(repo, number, api=api, expected_head=head)
        if plan == "update_branch":
            done = api("-X", "PUT", f"repos/{repo}/pulls/{number}/update-branch", check=False,
                       payload={"expected_head_sha": head})
            return "update_branch" if done is not None else "update_refused"
        done = api("-X", "POST", f"repos/{repo}/actions/runs/{run['id']}/rerun", check=False)
        return "rerun_full" if done is not None else "rerun_refused"
    except Exception as exc:  # noqa: BLE001 - pre-run is an optimisation; any failure = Rank-2 waits its turn
        return f"skip:error:{type(exc).__name__}"
