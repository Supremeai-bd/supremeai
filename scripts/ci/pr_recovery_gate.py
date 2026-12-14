"""Failed-Job-First Recovery Gate for hold:ci-failed PRs.

When a new commit is pushed to a PR carrying `hold:ci-failed`, identifies the
exact job(s) that failed in the latest failed Unified CI/CD Pipeline run so ONLY
those jobs run first; only after they pass does `recovery-restore-rank` remove
`hold:ci-failed` and restore `queue:rank-N`.
"""
from __future__ import annotations

import json
import os
import sys
import subprocess  # nosec B404 - static list-argv gh CLI invocation only
from typing import Any, Callable

JOB_NAME_MAP: tuple[tuple[str, str], ...] = (
    # বাংলা (R2): Guardian (১১৬ রানে ১৪ বার লাল) ও fatal-gate আগে ম্যাপে ছিল না → failed-তালিকা খালি → প্রতি
    # push-এ পুরো run। এরা সবসময় চলে, তাই recovery মানে শুধু এই সস্তা job; Heavy/CodeQL/Edge নয়।
    ("Guardian review", "guardian-preflight"),
    ("Cheap fatal", "fatal-gate"),
    ("Fast Safety Gate", "fast-gate"),
    ("Scoped governance", "syntax-and-governance-gate"),
    ("Edge-Gateway", "edge-gateway-gate"),  # বাংলা: আসল নাম "Tier 1: Edge-Gateway TS Gate" (হাইফেন) — আগে কখনো মিলত না
    ("Analyze (", "codeql"),
    ("Runtime", "runtime-readiness"),
    ("Readiness", "runtime-readiness"),
    ("Heavy Test Battery", "render-heavy-gate-fallback"),
)


try:
    from pr_ci_runs import pr_runs
except ImportError:  # pragma: no cover - package import path
    from .pr_ci_runs import pr_runs

MAX_RUNS_SCANNED = 10


def _gh_api(endpoint: str) -> Any:
    raw = subprocess.check_output(
        ["gh", "api", endpoint],  # nosec B603 B607 - static gh api invocation
        text=True,
        timeout=30,
    )
    return json.loads(raw) if raw.strip() else {}


def map_job_name(display_name: str) -> str | None:
    """Map a GitHub Actions job display name to its workflow job key."""
    for marker, key in JOB_NAME_MAP:
        if marker in display_name:
            return key
    return None


def resolve_recovery_jobs(
    repo: str,
    branch: str,
    labels: set[str],
    api: Callable[[str], Any] = _gh_api,
) -> dict[str, Any]:
    """Return {'recovery_mode': bool, 'failed_jobs': list[str]} for a PR."""
    if "hold:ci-failed" not in labels or not branch:
        return {"recovery_mode": False, "failed_jobs": []}
    try:
        # বাংলা (R1): আগে শুধু `status=failure` — কিন্তু fail-fast লাল run-কে `cancelled` করে দেয় (১১৬ রানে
        # ৫৪টি লাল run-এর ৪২টি, ৭৮%), তাই recovery প্রায় কখনো চালু হতো না ("Restore Queue Rank" ১০৮-এ ০ বার
        # success)। এখন সর্বশেষ completed pull_request run-গুলো নতুন→পুরনো দেখি: সফল run বা ম্যাপ-বহির্ভূত
        # failure → পুরো run (নিরাপদ দিক); superseded-cancelled (কোনো failure নেই) → এর আগের run।
        runs_resp = api(
            f"repos/{repo}/actions/workflows/unified-pipeline.yml/runs"
            f"?branch={branch}&status=completed&per_page={MAX_RUNS_SCANNED}"
        )
        # বাংলা (#2220 ধাপ ৪খ): PR CI = dispatch (`PR CI #`) বা পুরনো pull_request run — `pr_ci_runs` সংজ্ঞা
        for run in pr_runs(runs_resp)[:MAX_RUNS_SCANNED]:
            conclusion = run.get("conclusion")
            if conclusion and conclusion not in ("failure", "cancelled", "timed_out"):
                return {"recovery_mode": False, "failed_jobs": []}
            jobs_resp = api(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100")
            failed = [str(job.get("name") or "") for job in (jobs_resp.get("jobs") or [])
                      if job.get("conclusion") == "failure"]
            failed_keys = {mapped for name in failed if (mapped := map_job_name(name)) is not None}
            if failed_keys:
                return {"recovery_mode": True, "failed_jobs": sorted(failed_keys)}
            if failed:
                return {"recovery_mode": False, "failed_jobs": []}
        return {"recovery_mode": False, "failed_jobs": []}
    except Exception:
        return {"recovery_mode": False, "failed_jobs": []}


def live_labels(repo: str, pr_number: str, fallback: set[str],
                api: Callable[[str], Any] = _gh_api) -> set[str]:
    """বাংলা (R3): event payload-এর label বাসি — rank ফেরার পর queue যখন run-টি rerun করে, payload-এ তখনো
    `hold:ci-failed` থাকে, তাই full run না হয়ে আবার recovery হতো। এখন PR-এর *বর্তমান* label; API ব্যর্থ
    হলে payload (তখন বড়জোর আরেকটি recovery run — কখনো কম যাচাই নয়)।"""
    if not repo or not pr_number.isdigit():
        return fallback
    try:
        data = api(f"repos/{repo}/issues/{pr_number}/labels?per_page=100")
        return {str(item.get("name")) for item in data if isinstance(item, dict)}
    except Exception:
        return fallback


def recovery_jobs_passed(needs: dict[str, Any], recovery_jobs_csv: str) -> tuple[bool, str]:
    """True only when every requested recovery job actually ran and succeeded.

    বাংলা: skipped মানে যাচাই হয়নি — admin-hold/WAITING-এ সব job skip হলেও আগে
    "failure নেই" দেখে hold:ci-failed সরে rank ফিরত, কোনো টেস্ট না চালিয়েই।
    """
    jobs = [job for job in recovery_jobs_csv.split(",") if job.strip()]
    if not jobs:
        return False, "no_recovery_jobs"
    for job in jobs:
        result = str((needs.get(job.strip()) or {}).get("result") or "missing")
        if result != "success":
            return False, f"{job.strip()}={result}"
    return True, "all_recovery_jobs_succeeded"


def verify_main() -> int:
    try:
        needs = json.loads(os.environ.get("NEEDS_JSON") or "{}")
    except json.JSONDecodeError:
        needs = {}
    ok, reason = recovery_jobs_passed(needs if isinstance(needs, dict) else {},
                                      os.environ.get("RECOVERY_JOBS", ""))
    print(json.dumps({"recovery_verified": ok, "reason": reason}))
    return 0 if ok else 1


def main() -> int:
    if sys.argv[1:2] == ["verify"]:
        return verify_main()
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    branch = os.environ.get("HEAD_REF", "").strip()
    raw_labels = os.environ.get("PR_LABELS", "")
    labels = {lbl.strip() for lbl in raw_labels.split(",") if lbl.strip()}
    labels = live_labels(repo, os.environ.get("PR_NUMBER", "").strip(), labels, api=_gh_api)
    result = resolve_recovery_jobs(repo, branch, labels)
    mode = "true" if result["recovery_mode"] else "false"
    jobs_csv = "," + ",".join(result["failed_jobs"]) + "," if result["failed_jobs"] else ""
    gh_out = os.environ.get("GITHUB_OUTPUT", "").strip()
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as fh:
            fh.write(f"recovery_mode={mode}\n")
            fh.write(f"recovery_jobs={jobs_csv}\n")
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
