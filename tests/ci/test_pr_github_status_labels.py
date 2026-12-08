"""Tests for live GitHub PR status label derivation."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "ci" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_derive_github_status_labels_reflects_live_github_state():
    g = _load("pr_github_status_labels")
    q = _load("sync_pr_queue_labels")
    assert g.derive_github_status_labels({"mergeable": "CONFLICTING"}) == {"queue:merge-conflict"}
    assert g.derive_github_status_labels({"mergeStateStatus": "DIRTY"}) == {"queue:merge-conflict"}
    assert g.derive_github_status_labels({"mergeStateStatus": "BEHIND"}) == {"queue:needs-update"}
    assert g.derive_github_status_labels({"reviewDecision": "REVIEW_REQUIRED"}) == {"queue:needs-owner-review"}
    assert g.derive_github_status_labels({"reviewDecision": "CHANGES_REQUESTED"}) == {"queue:needs-owner-review"}
    assert g.derive_github_status_labels({
        "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "FAILURE"}],
    }) == {"queue:ci-failed"}
    assert g.derive_github_status_labels({
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "reviewDecision": "APPROVED",
        "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"}],
    }) == set()

    plan = q.build_label_plan(
        [{"repo": "supremeai", "pr": 10, "status": "open"}],
        {("supremeai", 10): []},
        pr_states={("supremeai", 10): {"mergeStateStatus": "BEHIND"}},
    )
    assert plan["set"][("supremeai", 10)] == ["queue:needs-update", "queue:rank-1"]


def test_idle_queue_promotes_mergeable_held_pr_but_keeps_owner_review_and_conflicts_held():
    q = _load("sync_pr_queue_labels")
    entries = [
        {"repo": "supremeai", "pr": 1, "status": "open"},
        {"repo": "supremeai", "pr": 2, "status": "open"},
        {"repo": "supremeai", "pr": 3, "status": "open"},
    ]
    labels = {
        ("supremeai", 1): ["queue:needs-owner-review"],
        ("supremeai", 2): ["hold:needs-fix", "queue:merge-conflict"],
        ("supremeai", 3): ["hold:needs-fix"],
    }
    states = {
        ("supremeai", 1): {"mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN"},
        ("supremeai", 2): {"mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"},
        ("supremeai", 3): {"mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN"},
    }
    plan = q.build_label_plan(entries, labels, pr_states=states)
    assert ("supremeai", 1) not in plan["set"]
    assert ("supremeai", 2) not in plan["set"]
    assert plan["set"][("supremeai", 3)] == ["queue:rank-1"]


def test_non_idle_queue_leaves_held_prs_untouched():
    q = _load("sync_pr_queue_labels")
    entries = [
        {"repo": "supremeai", "pr": 1, "status": "open"},
        {"repo": "supremeai", "pr": 2, "status": "open"},
    ]
    labels = {("supremeai", 1): [], ("supremeai", 2): ["hold:needs-fix"]}
    states = {
        ("supremeai", 1): {"mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN"},
        ("supremeai", 2): {"mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN"},
    }
    plan = q.build_label_plan(entries, labels, pr_states=states)
    assert plan["set"][("supremeai", 1)] == ["queue:rank-1"]
    assert ("supremeai", 2) not in plan["set"]
