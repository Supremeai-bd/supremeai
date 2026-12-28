"""PR priority-retry mapping (roadmap Plan A2, Lite 2026-12-28) — বিশুদ্ধ সিদ্ধান্ত ইঞ্জিন।

একই PR-এ নতুন commit বা re-trigger এলে আগের **নির্ভরযোগ্য** run-এর failed job
(একই SHA-এর পূর্ববর্তী attempt সহ) খুঁজে, তাদের log থেকে **শুধু failed test
file-গুলো** বর্তমান SHA-তে আগে চালানো হয় (priority stage); তারপর rank-gate হয়ে
বর্তমান CI lane-এ সব required check চালায়। আগের পুরো-shard retry-এর বদলে lite:
minimal env, কয়েকটা file — fail-fast সংকেত একই, খরচ এক দশমাংশের কম।

নীতি (fail-safe):
- আগের run অবশ্যই একই PR/workflow-এর **completed** হতে হবে; failure-cancel হলে
  job-level failure উদ্ধারে cancelled workflow-ও গ্রহণ করা হয়। একই head SHA-এর
  prior attempt গ্রহণযোগ্য (owner direction ২০২৬-১২-২১) — re-trigger/review re-run-এ
  discovery খালি পড়ত না। API-র `head_sha` synthetic merge commit হতে পারে, তাই
  nested PR head `pull_requests[].head.sha` ব্যবহার হয়।
- failed file পাওয়া না গেলে (CodeQL/infra job, log-এ pytest FAILED নেই) targeted
  retry হয় না — বর্তমান full CI lane তবু স্বাভাবিকভাবেই চলবে।
- prior run কেবল ordering hint — পুরোনো SHA-এর pass কখনো reuse নয়; প্রতিটি file
  নতুন SHA-তে বাস্তবে চলে।
"""

from __future__ import annotations

import re
from typing import Any

# Lite retry (owner 2026-12-28): আগের failed job-এর log থেকে pytest-এর
# FAILED/ERROR file-path টেনে শুধু ওই file-গুলো বর্তমান SHA-তে চালানো হয়।
# Command argv-র প্রথম অংশ constant; file-path গুলো validated (tests|apps|ops
# prefix, .py, কোনো `..` নয়) হয়ে তবেই argv-তে যায় — shell কখনো নয়।
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_FAILED_FILE_RE = re.compile(r"(?:^|\s)FAILED\s+((?:tests|apps|ops)/[\w./-]+\.py)(?:::|\s|$)")
_ERROR_FILE_RE = re.compile(r"(?:^|\s)ERROR\s+(?:collecting\s+)?((?:tests|apps|ops)/[\w./-]+\.py)(?:::|\s|$)")
_MAX_LITE_FILES = 20


def extract_failed_files(log_text: object) -> list[str]:
    """pytest log থেকে failed test file-এর sorted unique তালিকা (সীমা ২০)।"""
    if not isinstance(log_text, str) or not log_text:
        return []
    clean = _ANSI_RE.sub("", log_text)
    found = set(_FAILED_FILE_RE.findall(clean)) | set(_ERROR_FILE_RE.findall(clean))
    valid = sorted(f for f in found if ".." not in f and f.endswith(".py"))
    return valid[:_MAX_LITE_FILES]


def lite_pytest_command(files: list[str]) -> list[str]:
    """Lite retry-এর constant argv — addopts খালি করে শুধু দেওয়া file-গুলোই চলে।"""
    return [
        "python3", "-m", "pytest", *files,
        "-q", "-p", "no:cacheprovider", "-o", "addopts=", "--no-header",
    ]


def retryable_failed_jobs(jobs: list[Any]) -> list[tuple[str, "int | None"]]:
    """failed_job_names-এর id-সহ রূপ: [(নাম, job_id)] sorted; malformed → []।"""
    if not isinstance(jobs, list):
        return []
    items = jobs
    if len(jobs) == 1 and isinstance(jobs[0], dict) and isinstance(jobs[0].get("jobs"), list):
        items = jobs[0]["jobs"]
    by_name: dict[str, "int | None"] = {}
    for job in items:
        if not isinstance(job, dict):
            return []
        name = job.get("name")
        conclusion = job.get("conclusion")
        if not isinstance(name, str) or conclusion is None:
            return []
        if conclusion in _RETRYABLE_JOB_CONCLUSIONS:
            jid = job.get("id")
            jid = jid if isinstance(jid, int) else None
            if name not in by_name or (by_name[name] is None and jid is not None):
                by_name[name] = jid
    return sorted(by_name.items())


# Normal selection accepts completed runs; only failure-cancel recovery opts into `cancelled`.
_USABLE_RUN_CONCLUSIONS = {"failure", "success"}
# job-স্তরে retry-যোগ্য সমাপ্তি; timed_out-ও পুনরায় চালানো যায় (report-এ চিহ্নিত থাকে)।
_RETRYABLE_JOB_CONCLUSIONS = {"failure", "timed_out"}



def select_prior_run(runs: list[Any], current_sha: str, *, allow_cancelled: bool = False) -> dict | None:
    """সর্বশেষ উপযুক্ত পূর্ববর্তী run, অথবা None (fallback)।

    runs = workflow-runs API তালিকা (`workflow_runs` বা সরাসরি list)। সাধারণত
    completed+non-cancelled run-ই গ্রহণযোগ্য; failure-triggered workflow cancel-এর
    পর terminal failed job পড়ার জন্য caller চাইলে completed+cancelled-ও বেছে নিতে
    পারে। **একই head SHA-এর completed prior runও গ্রহণযোগ্য** (owner direction ২০২৬-১২-২১): একই commit-এর পূর্ববর্তী attempt/re-triggered run-ই "আগের failed job"-এর প্রাথমিক উৎস; বাদ দিলে re-trigger/review re-run-এ discovery খালি পড়ত। discover-এর সময় বর্তমান run in_progress বলে নিজেকে বাছে না। REST-এর workflow-run `head_sha`
    synthetic merge commit হতে পারে; PR run-এ nested `pull_requests[].head.sha`-ই
    source head। ambiguity = None।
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
        pull_requests = run.get("pull_requests")
        if isinstance(pull_requests, list) and pull_requests:
            pr_head_shas = []
            for pr in pull_requests:
                if not isinstance(pr, dict):
                    return None
                head = pr.get("head")
                head_sha = head.get("sha") if isinstance(head, dict) else None
                if not isinstance(head_sha, str):
                    return None
                pr_head_shas.append(head_sha)
            if len(set(pr_head_shas)) != 1:
                return None  # one workflow run cannot safely represent multiple PR heads
            head_sha = pr_head_shas[0]
        else:
            # Preserve compatibility with the pure-policy fixtures and non-PR callers.
            head_sha = run.get("head_sha")
        status = run.get("status")
        conclusion = run.get("conclusion")
        if not isinstance(head_sha, str) or not isinstance(status, str):
            return None
        usable_conclusions = _USABLE_RUN_CONCLUSIONS | ({"cancelled"} if allow_cancelled else set())
        if status != "completed" or conclusion not in usable_conclusions:
            continue  # queued/in-progress/skipped run নির্বাচন নয়
        # একই SHA-এর completed prior run = একই commit-এর আগের attempt — সেটাই
        # priority-retry-এর প্রাথমিক উৎস (owner direction ২০২৬-১২-২১); বাদ দেওয়া
        # হলো re-trigger/review re-run-এ discovery খালি পড়ত। বর্তমান run নিজে
        # in_progress বলে এখানে আসেই না।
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
