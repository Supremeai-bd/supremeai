"""Unit tests for scripts/ci/bounded_pr_recovery.py."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts" / "ci") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))

from bounded_pr_recovery import parse_rerun_count, plan_recovery  # noqa: E402


def test_parse_rerun_count_handles_missing_and_matching_shas() -> None:
    sha = "abcdef1234567890"
    assert parse_rerun_count([], sha) == 0
    assert parse_rerun_count(["plain comment"], sha) == 0
    assert parse_rerun_count(["<!-- bounded-ci-rerun:000000000000:2 -->"], sha) == 0
    assert (
        parse_rerun_count(
            [
                "<!-- bounded-ci-rerun:abcdef123456:1 -->",
                "<!-- bounded-ci-rerun:abcdef123456:2 -->",
            ],
            sha,
        )
        == 2
    )


def test_plan_recovery_unholds_resolved_conflicts_and_green_ci() -> None:
    prs = [
        {"number": 10, "isDraft": False, "mergeable": "MERGEABLE", "headRefOid": "aaa111222333", "labels": ["queue:needs-fix"], "comments": []},
        {"number": 11, "isDraft": False, "mergeable": "CONFLICTING", "headRefOid": "bbb111222333", "labels": ["queue:needs-fix"], "comments": []},
        {
            "number": 12,
            "isDraft": False,
            "mergeable": "MERGEABLE",
            "headRefOid": "ccc111222333",
            "labels": ["hold:ci-failed"],
            "comments": [],
            "latest_run": {"id": 900, "status": "completed", "conclusion": "success"},
        },
        {
            "number": 13,
            "isDraft": True,
            "mergeable": "MERGEABLE",
            "headRefOid": "ddd111222333",
            "labels": ["queue:needs-fix", "hold:ci-failed"],
            "comments": [],
            "latest_run": {"id": 901, "status": "completed", "conclusion": "failure"},
        },
    ]
    plan = plan_recovery(prs)
    assert plan["unhold_conflict"] == [10]
    assert plan["unhold_ci"] == [12]
    assert plan["reruns"] == []


def test_plan_recovery_enforces_per_sha_cap_and_batch_cap() -> None:
    prs = [
        {
            "number": 20,
            "isDraft": False,
            "mergeable": "MERGEABLE",
            "headRefOid": "111111111111aaaa",
            "labels": ["hold:ci-failed"],
            "comments": ["<!-- bounded-ci-rerun:111111111111:1 -->"],
            "latest_run": {"id": 101, "status": "completed", "conclusion": "failure"},
        },
        {
            "number": 21,
            "isDraft": False,
            "mergeable": "MERGEABLE",
            "headRefOid": "222222222222bbbb",
            "labels": ["hold:ci-failed"],
            "comments": [],
            "latest_run": {"id": 102, "status": "completed", "conclusion": "failure"},
        },
        {
            "number": 22,
            "isDraft": False,
            "mergeable": "MERGEABLE",
            "headRefOid": "333333333333cccc",
            "labels": ["hold:ci-failed"],
            "comments": [],
            "latest_run": {"id": 103, "status": "completed", "conclusion": "failure"},
        },
        {
            "number": 23,
            "isDraft": False,
            "mergeable": "MERGEABLE",
            "headRefOid": "444444444444dddd",
            "labels": ["hold:ci-failed"],
            "comments": [],
            "latest_run": {"id": 104, "status": "completed", "conclusion": "failure"},
        },
    ]
    plan = plan_recovery(prs, max_reruns_per_sha=1, max_batch=2)
    assert plan["skipped_cap"] == [20]
    assert [r["number"] for r in plan["reruns"]] == [21, 22]
    assert plan["reruns"][0]["next_count"] == 1
    assert plan["skipped_batch"] == [23]


def _failed(num: int, infra, behind: bool = False, failed_jobs=()) -> dict:
    return {"number": num, "isDraft": False, "mergeable": "MERGEABLE", "headRefOid": f"{num:012d}ffff",
            "labels": ["hold:ci-failed"], "comments": [],
            "mergeStateStatus": "BEHIND" if behind else "CLEAN",
            "latest_run": {"id": num, "status": "completed", "conclusion": "failure", "infra": infra,
                           "failed_jobs": list(failed_jobs)}}


def test_code_failure_gets_no_same_sha_rerun_owner_rule() -> None:
    # বাংলা (owner, ২০২৬-১২-১১): নতুন PR commit বা প্রাসঙ্গিক main পরিবর্তন ছাড়া CI-failed PR-এর rerun নয়।
    prs = [_failed(30, False), _failed(31, True), _failed(32, None),
           _failed(33, False, behind=True, failed_jobs=["Tier 1: Guardian review"])]
    plan = plan_recovery(prs, max_reruns_per_sha=1, max_batch=5)
    assert plan["skipped_code"] == [30]
    assert [(r["number"], r["action"]) for r in plan["reruns"]] == [
        (31, "rerun_failed"), (32, "rerun_failed"), (33, "update_branch")]


def test_infra_failure_classification() -> None:
    from bounded_pr_recovery import infra_failure

    def notes(*messages):
        return lambda job: [{"message": m} for m in messages]

    code = [{"name": "Tier 1", "conclusion": "failure", "databaseId": 1}]
    assert infra_failure(code, notes("Process completed with exit code 1.", "orphan guard: x_guard.py")) is False
    assert infra_failure(code, notes("The runner has received a shutdown signal.")) is True
    assert infra_failure(code, notes("gh: HTTP 502 Bad Gateway")) is True
    assert infra_failure(code, notes("expected 500 lines, got 501")) is False
    assert infra_failure([{"conclusion": "timed_out"}], notes()) is True
    assert infra_failure([{"conclusion": "success"}], notes()) is None

    def broken(job):
        raise OSError("annotations unavailable")
    assert infra_failure(code, broken) is None


# ---------------------------------------------------------------------------
# বাংলা (স্তর-১, ২০২৬-১২-১১): Rank-1, hold-মুক্ত PR-এর cancelled run bounded wake
# ---------------------------------------------------------------------------


def _rank1(num: int, conclusion: str, *, labels=None, behind: bool = False, comments=()) -> dict:
    return {"number": num, "isDraft": False, "mergeable": "MERGEABLE", "headRefOid": f"{num:012d}ffff",
            "labels": list(labels or ["queue:rank-1"]), "comments": list(comments),
            "mergeStateStatus": "BEHIND" if behind else "CLEAN",
            "latest_run": {"id": num, "status": "completed", "conclusion": conclusion}}


def test_rank1_cancelled_run_gets_bounded_rerun() -> None:
    # বাংলা: cancelled run (যেমন #2152) — Rank-1 hold-মুক্ত হলে ১ বার rerun।
    plan = plan_recovery([_rank1(40, "cancelled")], max_reruns_per_sha=1, max_batch=5)
    assert [(r["number"], r["action"]) for r in plan["reruns"]] == [(40, "rerun_failed")]
    assert plan["reruns"][0]["next_count"] == 1
    # বাংলা: marker-এ 12-অক্ষরের short SHA থাকে — _rank1-এর f-string ফরম্যাট হিসাব মিলিয়ে দেখি।
    assert plan["reruns"][0]["short_sha"] == "000000000040"


def test_rank1_cancelled_run_behind_gets_update_branch_not_rerun() -> None:
    # বাংলা: BEHIND-এ rerun পুরনো base-এই চলে — update-branchই অর্থবহ।
    plan = plan_recovery([_rank1(41, "cancelled", behind=True)], max_reruns_per_sha=1, max_batch=5)
    assert [(r["number"], r["action"]) for r in plan["reruns"]] == [(41, "update_branch")]


def test_rank1_cancelled_run_respects_per_sha_cap() -> None:
    # বাংলা: একই SHA-তে ২য় বার — cap ধরে skip (ইনফিনিট লুপ নয়)।
    pr = _rank1(42, "cancelled", comments=["<!-- bounded-ci-rerun:000000000042:1 -->"])
    plan = plan_recovery([pr], max_reruns_per_sha=1, max_batch=5)
    assert plan["reruns"] == []
    assert plan["skipped_cap"] == [42]


def test_rank1_held_or_conflicting_cancelled_run_not_woken() -> None:
    # বাংলা: hold/conflict থাকলে Rank-1-ও নিজে থেকে জাগে না।
    prs = [_rank1(43, "cancelled", labels=["queue:rank-1", "hold:owner-review"]),
           _rank1(44, "cancelled", labels=["queue:rank-1", "hold:ci-failed"]),
           _rank1(45, "cancelled", labels=["queue:rank-1", "queue:needs-fix"]),
           {"number": 46, "isDraft": False, "mergeable": "CONFLICTING", "headRefOid": "0" * 12 + "ffff",
            "labels": ["queue:rank-1"], "comments": [], "mergeStateStatus": "DIRTY",
            "latest_run": {"id": 46, "status": "completed", "conclusion": "cancelled"}}]
    plan = plan_recovery(prs, max_reruns_per_sha=1, max_batch=5)
    assert plan["reruns"] == []


def test_rank1_success_or_failure_cancelled_only() -> None:
    # বাংলা: success/skipped/failure run-এ এই লেন কিছু করে না (failure hold-লেনের কাজ)।
    prs = [_rank1(47, "success"), _rank1(48, "failure"), _rank1(49, "")]
    plan = plan_recovery(prs, max_reruns_per_sha=1, max_batch=5)
    assert plan["reruns"] == []


def test_rank1_cancelled_draft_not_woken_and_reason_is_recorded() -> None:
    draft = {**_rank1(50, "cancelled"), "isDraft": True}
    assert plan_recovery([draft], max_reruns_per_sha=1, max_batch=5)["reruns"] == []
    plan = plan_recovery([_rank1(51, "cancelled")], max_reruns_per_sha=1, max_batch=5)
    assert plan["reruns"][0]["reason"] == "rank1_cancelled"  # বাংলা: কমেন্টে "cancelled" লেখা হয়, "failed" নয়


def test_rank1_fail_fast_cancelled_run_with_real_failure_not_woken() -> None:
    # বাংলা (#2197 follow-up): fail-fast `gh run cancel` আসল লাল run-কেও `cancelled` করে। সেখানে একটা job
    # `failure` — একই SHA-র rerun আবার লাল হবে, তাই সীমিত rerun নষ্ট নয়; সত্যিকারের বাধাপ্রাপ্ত run জাগে।
    pr = _rank1(52, "cancelled")
    pr["latest_run"]["failed_jobs"] = ["Tier 1: Cheap fatal syntax & workflow checks"]
    assert plan_recovery([pr], max_reruns_per_sha=1, max_batch=5)["reruns"] == []
    clean = _rank1(53, "cancelled")
    clean["latest_run"]["failed_jobs"] = []
    assert [r["number"] for r in plan_recovery([clean], max_reruns_per_sha=1, max_batch=5)["reruns"]] == [53]
