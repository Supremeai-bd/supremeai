"""Passed PR waiting for admin approval or rank is never re-run until Rank 1 (owner rule 2026-12-10).

বাংলা: wake_landing-এর অপেক্ষা-নীতি আর owner-approved landing-only rerun। FakeApi/fixture
test_owner_approval.py থেকে (একই offline API চুক্তি)।
"""

from __future__ import annotations

import pytest

from scripts.ci import owner_approval as oa
from test_owner_approval import REPO, VERIFIED, FakeApi


def _wake(api, **kwargs):
    from scripts.ci import queue_landing_hold as qlh

    return qlh.wake_landing(REPO, "5" * 40, api=api, **kwargs)


def test_labeled_wake_waits_only_for_trailing_jobs_then_reruns_only_landing():
    """বাংলা (#2050): hold-এর ৪০s পরে Approve — warning-summary তখনো চলছিল, job rerun প্রত্যাখ্যাত হতো।
    landing শেষ কিন্তু run চলমান → সীমিত অপেক্ষা, তারপর শুধু landing job।"""
    sleeps: list[float] = []
    api = FakeApi([], runs={"statuses": ["in_progress", "in_progress", "completed"],
                            "jobs": [VERIFIED, {"id": 77, "name": oa.LANDING_JOB, "status": "completed",
                                                "conclusion": "success"}]})
    assert _wake(api, wait_s=150, sleep=sleeps.append) == "rerun_landing"
    assert len(sleeps) == 2 and api.writes("POST") == [(f"repos/{REPO}/actions/jobs/77/rerun", None)]


def test_labeled_wake_never_waits_on_real_running_ci():
    """বাংলা: landing এখনো চলেনি = আসল CI চলছে; সেই run নিজেই land করবে — lock আটকে অপেক্ষা নয়।"""
    sleeps: list[float] = []
    api = FakeApi([], runs={"statuses": ["in_progress", "completed"],
                            "jobs": [dict(VERIFIED, status="in_progress", conclusion=None),
                                     {"id": 77, "name": oa.LANDING_JOB, "status": "queued", "conclusion": None}]})
    assert _wake(api, wait_s=150, sleep=sleeps.append) == "running"
    assert sleeps == [] and not api.writes("POST")


def test_wake_gives_up_after_the_bounded_wait():
    clock = iter(range(0, 1000, 60))
    api = FakeApi([], runs={"statuses": ["in_progress"] * 50,
                            "jobs": [VERIFIED, {"id": 77, "name": oa.LANDING_JOB, "status": "completed",
                                                "conclusion": "success"}]})
    assert _wake(api, wait_s=150, sleep=lambda _: None, clock=lambda: next(clock)) == "running"
    assert not api.writes("POST")


def test_wake_never_blind_reruns_a_red_verification():
    api = FakeApi([], runs={"jobs": [dict(VERIFIED, conclusion="failure"),
                                     {"id": 77, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "skipped"}]})
    assert _wake(api) == "ci_not_green"
    assert not api.writes("POST")


def test_wake_reruns_the_whole_run_only_when_full_ci_never_ran():
    api = FakeApi([], runs={"jobs": [dict(VERIFIED, conclusion="skipped"),
                                     {"id": 77, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "skipped"}]})
    assert _wake(api) == "rerun_full"
    assert api.writes("POST") == [(f"repos/{REPO}/actions/runs/7/rerun", None)]


def _check(name, conclusion, url=""):
    return {"name": name, "status": "COMPLETED", "conclusion": conclusion, "detailsUrl": url}


OWNER_HELD_CHECKS = [
    _check("PR Verification", "SUCCESS"),
    _check("PR Landing Decision", "SUCCESS", "https://github.com/o/r/actions/runs/41/job/42"),
    _check("Owner Review Hold (out of queue)", "SUCCESS"),
    _check("Merge Verified PR", "SKIPPED"),
]


def test_rank1_waker_reruns_only_the_landing_of_an_owner_approved_green_pr(monkeypatch):
    """বাংলা: approve-এর পর PR Rank 1-এ উঠলে — full CI নয়, gate নয়, শুধু landing (approval পড়তে)।"""
    from scripts.ci import queue_landing_hold as qlh

    assert qlh.owner_released_landing(OWNER_HELD_CHECKS) == ("41", "42")
    calls = []
    monkeypatch.setattr(qlh.subprocess, "check_call", lambda argv, **kw: calls.append(argv))
    assert qlh.rerun_held_landing("supremeai", 5, OWNER_HELD_CHECKS, dry=False) is True
    assert calls == [["gh", "run", "rerun", "41", "--job", "42", "--repo", "Supremeai-bd/supremeai"]]


@pytest.mark.parametrize("index,conclusion", [
    (0, "FAILURE"), (0, "SKIPPED"), (1, "FAILURE"), (2, "SKIPPED"), (3, "SUCCESS"), (3, "FAILURE"),
])
def test_owner_released_landing_needs_green_ci_and_a_real_owner_hold(index, conclusion):
    from scripts.ci import queue_landing_hold as qlh

    checks = [dict(c) for c in OWNER_HELD_CHECKS]
    checks[index]["conclusion"] = conclusion
    assert qlh.owner_released_landing(checks) is None
    assert qlh.owner_released_landing([dict(c, detailsUrl="") for c in OWNER_HELD_CHECKS]) is None
