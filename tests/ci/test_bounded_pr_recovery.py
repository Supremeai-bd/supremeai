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
