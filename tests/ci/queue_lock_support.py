"""Shared reader for the skip-safe `pr-queue-refresh` lock expression.

বাংলা: GitHub job-level concurrency `if:`-এর আগে মূল্যায়ন করে, আর একটি group-এ মাত্র একটি pending
job রাখে (নতুনটা এলে পুরোনো pending বাতিল)। তাই যে job skip হবে সেটাও pending main-push refresh
বাতিল করত। এখন প্রতিটি lock-job-এর group:

    ${{ (<job-এর নিজের if, হুবহু>) && 'pr-queue-refresh' ||
    format('pr-queue-refresh-idle-{0}-{1}-<job-id>', github.run_id, github.run_attempt) }}

`active_lock()` সেই রূপ যাচাই করে (শর্ত == job-এর `if:`, idle group এক রানে এই job-এরই) এবং
সক্রিয় অবস্থায় যে lock নেওয়া হয় তার নাম ও cancel-in-progress ফেরত দেয় — যাতে "একই lock" টেস্টগুলো
আগের মতোই কঠোর থাকে।
"""

from __future__ import annotations

import re
from typing import Any

QUEUE_LOCK = "pr-queue-refresh"
_SKIP_SAFE = re.compile(
    r"^\$\{\{ \((?P<cond>.+)\) && '(?P<lock>[\w-]+)' \|\| "
    r"format\('(?P<idle>[\w-]+)-idle-\{0\}-\{1\}-(?P<job>[\w-]+)', github\.run_id, github\.run_attempt\) \}\}$"
)


def squash(text: str) -> str:
    return " ".join(str(text).split())


def active_lock(job_id: str, job: dict[str, Any]) -> tuple[str, bool]:
    """(সক্রিয় lock-এর নাম, cancel-in-progress) — skip-unsafe রূপ হলে AssertionError।"""
    conc = job.get("concurrency") or {}
    group = squash(conc.get("group", ""))
    found = _SKIP_SAFE.fullmatch(group)
    if found is None:
        # শর্তহীন job সবসময় চলে — তখন সরল group নিরাপদ; শর্তযুক্ত job-এ নয়।
        assert "if" not in job, f"{job_id}: conditional job holds a bare `{group}` lock (skip-unsafe)"
        return group, conc.get("cancel-in-progress")
    assert found["cond"] == squash(job["if"]), f"{job_id}: lock condition drifted from its `if:`"
    assert found["idle"] == found["lock"] and found["job"] == job_id, f"{job_id}: idle group not unique to this job"
    return found["lock"], conc.get("cancel-in-progress")
