"""Skip-safety of the shared `pr-queue-refresh` lock.

বাংলা (root cause, ২০২৬-১২-০৯): main-push-এর "Auto-Update Open PRs on Main Push" ৬০টার ৩টায়
"Canceling since a higher priority waiting request for pr-queue-refresh exists" হয়ে বাতিল হয়েছিল।
তিনবারই একই PR রানের re-run-এ `auto-update-open-prs` job (pull_request-এ `if:` মিথ্যা, তাই skip) কয়েক
সেকেন্ড আগে group-এ ঢুকে pending-এর জায়গা নেয় — GitHub concurrency `if:`-এর আগে ধরে আর মাত্র একটি
pending রাখে। rank-1 BEHIND PR তখন পরের main push/nightly পর্যন্ত (≤২৪ ঘণ্টা) আটকে থাকত।
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from nightly_ops_support import nightly_files
from queue_lock_support import QUEUE_LOCK, active_lock

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def _lock_jobs():
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        for job_id, job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
            if QUEUE_LOCK in str((job.get("concurrency") or {}).get("group", "")):
                yield f"{path.name}:{job_id}", job_id, job


LOCK_JOBS = list(_lock_jobs())


def test_every_known_queue_writer_still_takes_the_lock():
    names = {name for name, _, _ in LOCK_JOBS}
    nightly = {p.name for p in nightly_files()}
    assert {
        "_ci-queue-ops.yml:auto-update-open-prs",  # বাংলা: unified-pipeline.yml → ci-queue-ops (একই রান)
        # বাংলা (approval-loss fix): hold-release per-PR group-এ; queue লেখা (wake/rank) এই job-এ, lock-এর ভেতরে।
        "pr-queue-controller.yml:queue-sync-after-approval",
        "pr-queue-controller.yml:wake-rank1-if-skipped",
        "pr-queue-controller.yml:wake-rank1-on-labeled",
    } <= names
    assert any(n.split(":")[0] in nightly and n.endswith(":pr-queue-rank-sync") for n in names)


@pytest.mark.parametrize("name,job_id,job", LOCK_JOBS, ids=[n for n, _, _ in LOCK_JOBS])
def test_lock_is_taken_only_when_the_job_will_actually_run(name, job_id, job):
    # বাংলা: শর্ত == নিজের `if:` (drift নয়), idle group অনন্য, সক্রিয় হলে একই serial lock — cancel নয়।
    assert active_lock(job_id, job) == (QUEUE_LOCK, False), name


def test_skip_unsafe_or_drifted_locks_are_rejected():
    cond = "github.event_name == 'push'"
    good = {"if": cond, "concurrency": {"group": (
        f"${{{{ ({cond}) && 'pr-queue-refresh' || "
        "format('pr-queue-refresh-idle-{0}-{1}-j', github.run_id, github.run_attempt) }}"),
        "cancel-in-progress": False}}
    assert active_lock("j", good) == (QUEUE_LOCK, False)
    with pytest.raises(AssertionError, match="skip-unsafe"):
        active_lock("j", {"if": cond, "concurrency": {"group": QUEUE_LOCK}})
    with pytest.raises(AssertionError, match="drifted"):
        active_lock("j", {**good, "if": "github.event_name == 'schedule'"})
    with pytest.raises(AssertionError, match="unique"):
        active_lock("other", good)
    # শর্তহীন job সবসময় চলে — সরল lock বৈধ।
    assert active_lock("j", {"concurrency": {"group": QUEUE_LOCK, "cancel-in-progress": False}}) == (QUEUE_LOCK, False)


def test_no_workflow_uses_a_status_function_in_concurrency():
    """বাংলা (২০২৬-১২-১১): `always()` concurrency-তে → GitHub পুরো ফাইল বাতিল করে (pr-queue-controller ৩ ঘণ্টা মৃত ছিল)।"""
    from queue_lock_support import STATUS_FN

    bad = []
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        scopes = [("<top>", data.get("concurrency"))] + [
            (job_id, (job or {}).get("concurrency")) for job_id, job in (data.get("jobs") or {}).items()]
        for job_id, conc in scopes:
            group = conc.get("group") if isinstance(conc, dict) else conc
            if group and STATUS_FN.search(str(group)):
                bad.append(f"{path.name}:{job_id}")
    assert not bad, bad
