"""ai_pr_review_helpers — automation-PR শনাক্তকরণ ও in-flight CI cancel (#3166)।"""

from __future__ import annotations

import json
from types import SimpleNamespace

from ops.ci import ai_pr_review_helpers as helpers


def _meta(ref: str = "", title: str = "") -> dict:
    return {"head": {"ref": ref}, "title": title}


def test_is_automation_pr_by_branch_prefix():
    assert helpers.is_automation_pr(_meta("chore/pr-queue-reconcile-123", "anything"))
    assert helpers.is_automation_pr(_meta("chore/docs-auto-regen-x", "anything"))


def test_is_automation_pr_by_title_prefix_case_insensitive():
    assert helpers.is_automation_pr(_meta("feat/x", "chore: auto-reconcile pr queue (#1)"))
    assert helpers.is_automation_pr(_meta("feat/x", "CHORE(CI): AUTO-REGENERATE stale derived files"))
    assert helpers.is_automation_pr(_meta("CHORE/PR-QUEUE-RECONCILE-X", ""))


def test_is_automation_pr_rejects_regular_prs_and_empty_meta():
    assert not helpers.is_automation_pr(_meta("feat/tower", "feat(tower): add tool"))
    assert not helpers.is_automation_pr({})
    assert not helpers.is_automation_pr(_meta())


def _fake_run(listing_rc=0, listing_stdout="{}", cancel_rc=0):
    calls: list[list[str]] = []

    def run(cmd):
        calls.append(cmd)
        if cmd[-1].endswith("/cancel"):
            return SimpleNamespace(returncode=cancel_rc, stdout="")
        return SimpleNamespace(returncode=listing_rc, stdout=listing_stdout)

    return run, calls


def test_cancel_inflight_no_sha_no_calls():
    run, calls = _fake_run()
    assert helpers.cancel_inflight_pr_ci("o/r", "", run) == 0
    assert calls == []


def test_cancel_inflight_listing_failure_is_fail_open():
    run, _calls = _fake_run(listing_rc=1)
    assert helpers.cancel_inflight_pr_ci("o/r", "abc", run) == 0


def test_cancel_inflight_bad_json_is_fail_open():
    run, _calls = _fake_run(listing_stdout="not-json")
    assert helpers.cancel_inflight_pr_ci("o/r", "abc", run) == 0


def test_cancel_inflight_stops_only_queued_and_running_int_ids():
    listing = json.dumps({"workflow_runs": [
        {"id": 11, "status": "queued"},
        {"id": 12, "status": "in_progress"},
        {"id": 13, "status": "completed"},
        {"id": "14", "status": "queued"},
    ]})
    run, calls = _fake_run(listing_stdout=listing)
    assert helpers.cancel_inflight_pr_ci("o/r", "abc", run) == 2
    cancel_targets = [c[-1] for c in calls if c[-1].endswith("/cancel")]
    assert cancel_targets == [
        "repos/o/r/actions/runs/11/cancel",
        "repos/o/r/actions/runs/12/cancel",
    ]


def test_cancel_inflight_cancel_failure_not_counted():
    listing = json.dumps({"workflow_runs": [{"id": 11, "status": "queued"}]})
    run, _calls = _fake_run(listing_stdout=listing, cancel_rc=1)
    assert helpers.cancel_inflight_pr_ci("o/r", "abc", run) == 0
