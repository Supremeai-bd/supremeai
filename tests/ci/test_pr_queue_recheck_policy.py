"""Tests for failed-job pre-recheck gate and last_rank + 1 FIFO slot policy."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "ci" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_next_rank_slot_appends_to_highest_existing_rank():
    p = _load("pr_queue_recheck_policy")
    assert p.next_rank_slot({}) == 1
    assert p.next_rank_slot({("supremeai", 1): ["queue:rank-1"], ("supremeai", 2): ["queue:rank-2"]}) == 3
    assert p.next_rank_slot({("supremeai", 2): ["queue:rank-2"], ("supremeai", 5): ["queue:rank-5"]}) == 6


def test_can_reenter_rank_after_fix_enforces_owner_conflict_and_failed_check():
    p = _load("pr_queue_recheck_policy")
    clean = {"mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "statusCheckRollup": [{"name": "t1", "conclusion": "SUCCESS"}]}
    assert p.can_reenter_rank_after_fix(clean, ["hold:needs-fix"]) is True
    assert p.can_reenter_rank_after_fix(clean, ["queue:needs-owner-review"]) is False
    assert p.can_reenter_rank_after_fix({"mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"}, ["hold:needs-fix"]) is False
    failing = {
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "statusCheckRollup": [{"name": "Tier 1: Scoped governance", "conclusion": "FAILURE"}],
    }
    assert p.can_reenter_rank_after_fix(failing, ["queue:ci-failed"]) is False


def test_plan_failed_job_recheck_or_rank_routes_each_state():
    p = _load("pr_queue_recheck_policy")
    all_labels = {("supremeai", 10): ["queue:rank-1"], ("supremeai", 11): ["queue:rank-2"]}
    assert p.plan_failed_job_recheck_or_rank({"mergeable": "MERGEABLE"}, ["queue:needs-owner-review"], all_labels) == {
        "action": "hold_owner_review"
    }
    assert p.plan_failed_job_recheck_or_rank({"mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"}, [], all_labels) == {
        "action": "hold_conflict"
    }
    assert p.plan_failed_job_recheck_or_rank(
        {"mergeable": "MERGEABLE", "statusCheckRollup": [{"name": "Analyze (python)", "conclusion": "FAILURE"}]},
        ["queue:ci-failed"],
        all_labels,
    ) == {"action": "rerun_failed_job", "job": "Analyze (python)"}
    assert p.plan_failed_job_recheck_or_rank(
        {"mergeable": "MERGEABLE", "statusCheckRollup": [{"name": "Analyze (python)", "conclusion": "SUCCESS"}]},
        ["hold:needs-fix"],
        all_labels,
    ) == {"action": "assign_rank", "rank": 3}


def test_build_label_plan_holds_pr_until_failed_check_clears():
    q = _load("sync_pr_queue_labels")
    entries = [{"repo": "supremeai", "pr": 1875, "status": "open"}]
    labels = {("supremeai", 1875): ["hold:needs-fix", "queue:ci-failed"]}

    still_failing = {
        ("supremeai", 1875): {
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "statusCheckRollup": [{"name": "test_guard", "conclusion": "FAILURE"}],
        }
    }
    plan_red = q.build_label_plan(entries, labels, pr_states=still_failing)
    assert "queue:rank-1" not in plan_red["set"].get(("supremeai", 1875), [])

    cleared = {
        ("supremeai", 1875): {
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "statusCheckRollup": [{"name": "test_guard", "conclusion": "SUCCESS"}],
        }
    }
    plan_green = q.build_label_plan(entries, labels, pr_states=cleared)
    assert plan_green["set"][("supremeai", 1875)] == ["queue:rank-1"]
