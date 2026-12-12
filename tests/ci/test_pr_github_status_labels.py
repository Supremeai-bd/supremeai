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
    assert g.derive_github_status_labels({"mergeable": "CONFLICTING"}) == {"hold:merge-conflict"}
    assert g.derive_github_status_labels({"mergeStateStatus": "DIRTY"}) == {"hold:merge-conflict"}
    assert g.derive_github_status_labels({"mergeStateStatus": "BEHIND"}) == {"queue:needs-update"}
    assert g.derive_github_status_labels({"reviewDecision": "REVIEW_REQUIRED"}) == {"hold:owner-review"}
    assert g.derive_github_status_labels({"reviewDecision": "CHANGES_REQUESTED"}) == {"hold:owner-review"}
    assert g.derive_github_status_labels({
        "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "FAILURE"}],
    }) == {"hold:ci-failed"}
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


def test_wake_never_dispatches_an_unlandable_run_when_rerun_fails(monkeypatch):
    """বাংলা (#2024): rerun ব্যর্থ হলে আগে workflow_dispatch হতো — dispatch run land করে না, আর সেটিই পরে
    সর্বশেষ run হয়ে প্রতিটি wake-কে নিষ্ফল rerun-এ আটকাত। এখন শুধু pull_request run, নইলে পরের wake।"""
    import json, subprocess
    q = _load("sync_pr_queue_labels")
    entries = [{"repo": "supremeai", "pr": 7}]
    monkeypatch.setattr(q, "_pr_live_meta", lambda repo, pr: (set(), "MERGEABLE", False))
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: json.dumps({
        "headRefOid": "f" * 40,
        "isDraft": False,
        "mergeStateStatus": "CLEAN",
        "statusCheckRollup": [{"name": "PR Verification", "status": "COMPLETED", "conclusion": "SKIPPED"}],
    }))
    queries: list[list[str]] = []
    monkeypatch.setattr(q, "_gh", lambda args: queries.append(args) or json.dumps(
        {"workflow_runs": [{"id": 48123133363, "event": "pull_request", "head_sha": "f" * 40}]}))
    calls: list[list[str]] = []

    def fake_call(cmd, **kw):
        calls.append(cmd)
        if cmd[:3] == ["gh", "run", "rerun"]:
            raise subprocess.CalledProcessError(1, cmd)
        return 0

    monkeypatch.setattr(subprocess, "check_call", fake_call)
    assert q.wake_waiting_eligible_prs(entries, "supremeai") == []
    assert calls == [["gh", "run", "rerun", "48123133363", "--repo", "Supremeai-bd/supremeai"]]
    # বাংলা: client-side `pr_ci_runs` filter; প্রথম query = dispatch-job দৃশ্যমানতা (pull_request run → কিছু যোগ নয়)
    assert len(queries) == 2 and all("event=" not in query[1] for query in queries)


def test_idle_queue_promotes_mergeable_held_pr_but_keeps_owner_review_and_conflicts_held():
    q = _load("sync_pr_queue_labels")
    entries = [
        {"repo": "supremeai", "pr": 1, "status": "open"},
        {"repo": "supremeai", "pr": 2, "status": "open"},
        {"repo": "supremeai", "pr": 3, "status": "open"},
    ]
    labels = {
        ("supremeai", 1): ["hold:owner-review"],
        ("supremeai", 2): ["hold:needs-fix", "hold:merge-conflict"],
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


def test_pr_size_policy_routes_large_prs_to_owner_without_blocking():
    """maintainability plan §10.6: net-LOC cap is a *label policy*, not a gate.

    A large PR must not be blocked (a 1,000-line security fix is legitimate),
    but it must not merge silently either — it lands on the same owner-review
    label the queue already respects.
    """
    g = _load("pr_github_status_labels")

    # net LOC, not gross: a refactor that moves code must not be punished.
    assert g.pr_net_loc({"additions": 1000, "deletions": 100}) == 900
    assert g.pr_net_loc({"additions": 900, "deletions": 900}) == 0
    assert g.pr_net_loc({"additions": 200, "deletions": 0}) == 200

    # absent fields mean "unknown", never "zero-line PR".
    assert g.pr_net_loc({}) is None
    assert g.is_large_pr({}) is False

    assert g.is_large_pr({"additions": 401, "deletions": 0}) is True
    assert g.is_large_pr({"additions": 400, "deletions": 0}) is False  # boundary is exclusive

    assert g.derive_github_status_labels({"additions": 900, "deletions": 10}) == {"hold:owner-review"}
    # a big-but-net-zero refactor stays clean — the rule is about bloat, not churn.
    assert g.derive_github_status_labels({"additions": 900, "deletions": 900}) == set()
    assert g.derive_github_status_labels({"additions": 10, "deletions": 0}) == set()


def test_pr_size_label_does_not_displace_other_labels():
    """The size rule adds; it must never overwrite what live state already said."""
    g = _load("pr_github_status_labels")
    labels = g.derive_github_status_labels({
        "mergeStateStatus": "BEHIND",
        "reviewDecision": "APPROVED",
        "additions": 2000,
        "deletions": 100,
    })
    assert labels == {"queue:needs-update", "hold:owner-review"}


def test_advisory_observer_failure_never_marks_a_pr_ci_failed():
    # #2001 (2026-12-09): the read-only `continue-on-error` warning summary went red and a green PR
    # was thrown out of the queue as hold:ci-failed. A real failure next to it must still count.
    g = _load("pr_github_status_labels")
    observer = {"name": "Summarize Workflow Warnings", "status": "COMPLETED", "conclusion": "FAILURE"}
    real = {"name": "Tier 1: Scoped governance & contracts", "status": "COMPLETED", "conclusion": "FAILURE"}
    assert g.derive_github_status_labels({"statusCheckRollup": [observer]}) == set()
    assert g.derive_github_status_labels({"statusCheckRollup": [observer, real]}) == {"hold:ci-failed"}
    assert g.gating_checks([observer, real, "junk", None]) == [real]
    r = _load("pr_queue_recheck_policy")
    state = {"mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "statusCheckRollup": [observer]}
    assert r.last_failed_check(state) is None and r.can_reenter_rank_after_fix(state, ["hold:ci-failed"])
    assert r.last_failed_check({**state, "statusCheckRollup": [observer, real]}) == real["name"]
    c = _load("pr_queue_consolidation")
    ok = {"name": "PR Verification", "status": "COMPLETED", "conclusion": "SUCCESS"}
    assert c.ci_state([observer, ok]) == "ok"
    assert c.ci_state([observer]) == "unknown"  # an observer alone is never evidence of green
    assert c.ci_state([observer, real]) == "failed"


def test_advisory_check_names_match_the_continue_on_error_jobs_in_workflows():
    # Drift guard: only jobs that really are `continue-on-error: true` may be ignored, and every such
    # job that reports on PRs must be listed — otherwise its red would hold PRs again.
    import yaml

    g = _load("pr_github_status_labels")
    names = set()
    for wf_path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        wf = yaml.safe_load(wf_path.read_text(encoding="utf-8")) or {}
        for job_id, job in (wf.get("jobs") or {}).items():
            if isinstance(job, dict) and job.get("continue-on-error") is True:
                names.add(str(job.get("name") or job_id))
    assert names and set(g.ADVISORY_CHECK_NAMES) == names
