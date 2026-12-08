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
