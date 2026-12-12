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


STATUS_FN = re.compile(r"\b(?:always|success|failure|cancelled)\(\)")
STATUS_PREFIX = re.compile(r"^(?:!?(?:always|success|failure|cancelled)\(\) && )+")


def squash(text: str) -> str:
    return " ".join(str(text).split())


def _if_forms(condition: str) -> set[str]:
    """বাংলা: `if:` হুবহু, অথবা status-function prefix বাদে (বাইরের এক জোড়া বন্ধনী থাকলে সেটাও বাদে)।"""
    text = squash(condition)
    bare = STATUS_PREFIX.sub("", text)
    forms = {text}
    if bare != text:
        forms.add(bare)
        if bare.startswith("(") and bare.endswith(")"):
            depth = 0
            for index, char in enumerate(bare):
                depth += {"(": 1, ")": -1}.get(char, 0)
                if depth == 0 and index < len(bare) - 1:
                    break
            else:
                forms.add(bare[1:-1])
    return forms


def active_lock(job_id: str, job: dict[str, Any]) -> tuple[str, bool]:
    """(সক্রিয় lock-এর নাম, cancel-in-progress) — skip-unsafe রূপ হলে AssertionError।"""
    conc = job.get("concurrency") or {}
    group = squash(conc.get("group", ""))
    found = _SKIP_SAFE.fullmatch(group)
    if found is None:
        # শর্তহীন job সবসময় চলে — তখন সরল group নিরাপদ; শর্তযুক্ত job-এ নয়।
        assert "if" not in job, f"{job_id}: conditional job holds a bare `{group}` lock (skip-unsafe)"
        return group, conc.get("cancel-in-progress")
    # বাংলা: concurrency-তে status function অবৈধ (GitHub পুরো workflow বাতিল করে), তাই `if:`-এর শুরুর
    # `always() && ` / `!cancelled() && ` বাদ দিয়ে তুলনা — বাকি শর্ত হুবহু এক থাকতে হবে।
    assert not STATUS_FN.search(found["cond"]), f"{job_id}: status function inside concurrency (invalid workflow)"
    assert found["cond"] in _if_forms(job["if"]), f"{job_id}: lock condition drifted from its `if:`"
    assert found["idle"] == found["lock"] and found["job"] == job_id, f"{job_id}: idle group not unique to this job"
    return found["lock"], conc.get("cancel-in-progress")
