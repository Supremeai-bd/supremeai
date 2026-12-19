"""PR priority-retry mapping (roadmap Plan A2) — বিশুদ্ধ সিদ্ধান্ত ইঞ্জিন।

একই PR-এ নতুন commit এলে আগের **নির্ভরযোগ্য** run-এর failed job আগে নতুন
SHA-তে চলে (priority stage); সব pass হলে বাকি required jobs parallel।
নীতি (প্ল্যান অনুযায়ী, fail-safe):

- আগের run অবশ্যই একই repo/workflow-এর **completed** ও **non-cancelled**
  attempt হতে হবে এবং head SHA ভিন্ন হতে হবে; ambiguous/incomplete/API-ত্রুটি
  হলে guessing নয় — স্বাভাবিক full parallel flow (খালি retry তালিকা)।
- শুধুমাত্র জানা ম্যাপযোগ্য job (ব্যাটারি/গার্ড শার্ড) retry হয়; অজানা/CodeQL/
  infra job = unmapped → fallback (পুরো run parallel হবেই)।
- prior run কেবল ordering hint — পুরোনো SHA-এর pass কখনো reuse নয়; প্রতিটি
  mapped command নতুন SHA-তে বাস্তবে চলে।
"""

from __future__ import annotations

import os
import tempfile
from typing import Any

# বাংলা: sklearn-ধাঁচের scratch পথ — tempfile.gettempdir() দিয়ে প্ল্যাটফর্ম-নিরপেক্ষভাবে
# (Linux CI-তে ঠিক `/tmp/pr-battery-status.json`-ই থাকে; wrapped-ডেটা argv-তে নয়)।
_STATUS_JSON = os.path.join(tempfile.gettempdir(), "pr-battery-status.json")

# ম্যাপ: job name → চালানোর কমান্ড (constant argv; কোনো বাইরের ডেটা argv-তে নয়)।
# ব্যাটারি = assertion-সমতুল্য সেট (coverage ছাড়া — coverage মূল job-এই থাকে;
# v1-এ skip-optimization নেই, মূল job আবার চলবেই)।
_RETRY_COMMANDS: dict[str, list[list[str]]] = {
    "PR Tests (Tier 2 battery) (battery)": [
        [
            "python3", "scripts/ci/run_pytest_budgeted.py",
            "--budget-seconds", "480", "--stall-seconds", "150",
            "--status-json", _STATUS_JSON, "--",
            "@config/ci/pr-battery.args", "-n", "auto", "--dist", "worksteal",
        ],
    ],
    "PR Tests (Tier 2 battery) (guards)": [
        ["python3", "scripts/ci/import_time_ratchet.py"],
        ["python3", "scripts/ci/contract_fuzz_guard.py", "--check", "--max-time", "30"],
    ],
}

# সম্পূর্ণ/নির্ভরযোগ্য সমাপ্তি; cancelled/skipped রান = fallback (আগের মতোই full parallel)。
_USABLE_RUN_CONCLUSIONS = {"failure", "success"}
# job-স্তরে retry-যোগ্য সমাপ্তি; timed_out-ও পুনরায় চালানো যায় (report-এ চিহ্নিত থাকে)।
_RETRYABLE_JOB_CONCLUSIONS = {"failure", "timed_out"}


def map_jobs_to_commands(job_names: list[str]) -> tuple[list[list[str]], list[str]]:
    """(mapped commands সমতল তালিকা, unmapped job names)। অজানা = fallback-এর জন্য।"""
    commands: list[list[str]] = []
    unmapped: list[str] = []
    for name in sorted(set(job_names)):
        mapped = _RETRY_COMMANDS.get(name)
        if mapped:
            commands.extend(cmd[:] for cmd in mapped)
        else:
            unmapped.append(name)
    return commands, unmapped


def select_prior_run(runs: list[Any], current_sha: str) -> dict | None:
    """সর্বশেষ উপযুক্ত পূর্ববর্তী run, অথবা None (fallback)।

    runs = workflow-runs API তালিকা (`workflow_runs` বা সরাসরি list)। শুধুমাত্র
    completed+non-cancelled ও head_sha != current_sha গ্রহণযোগ্য; ambiguity = None।
    """
    if not isinstance(runs, list):
        return None
    items = runs
    if len(runs) == 1 and isinstance(runs[0], dict) and isinstance(runs[0].get("workflow_runs"), list):
        items = runs[0]["workflow_runs"]
    candidates = []
    for run in items:
        if not isinstance(run, dict):
            return None  # অপ্রত্যাশিত আকৃতি = ambiguous → fallback
        head_sha = run.get("head_sha")
        status = run.get("status")
        conclusion = run.get("conclusion")
        if not isinstance(head_sha, str) or not isinstance(status, str):
            return None
        if status != "completed" or conclusion not in _USABLE_RUN_CONCLUSIONS:
            continue  # incomplete/cancelled রান কখনো নির্বাচন নয়
        if head_sha == current_sha:
            continue  # বর্তমান SHA নয়; শুধু পূর্ববর্তী
        created = run.get("created_at") or ""
        candidates.append((created, run))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[-1][1]


def failed_job_names(jobs: list[Any]) -> list[str]:
    """jobs API তালিকা থেকে retry-যোগ্য ব্যর্থ job-এর নাম (deterministic ক্রম)।

    কোনো job-এর আকৃতি অপ্রত্যাশিত হলে খালি তালিকা (fallback)। cancelled/
    skipped job ব্যর্থ নয়।
    """
    if not isinstance(jobs, list):
        return []
    items = jobs
    if len(jobs) == 1 and isinstance(jobs[0], dict) and isinstance(jobs[0].get("jobs"), list):
        items = jobs[0]["jobs"]
    names: list[str] = []
    for job in items:
        if not isinstance(job, dict):
            return []
        name = job.get("name")
        conclusion = job.get("conclusion")
        if not isinstance(name, str) or conclusion is None:
            return []
        if conclusion in _RETRYABLE_JOB_CONCLUSIONS:
            names.append(name)
    return sorted(set(names))
