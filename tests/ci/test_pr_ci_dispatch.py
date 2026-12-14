"""PR event → queue triage → dispatch only Rank-1 / Rank-2 / admin hold / recovery (#2220 phase 4b).

বাংলা: আগে প্রতিটি PR event-এ পুরো unified-pipeline শুরু হয়ে non-Rank-1-এ ~৩০টি job skip করত। এখন হালকা triage
`pr-queue-events`-এর একটি job-এ; verdict 1 (WAITING) = কোনো run-ই নয়, অজানা = fail-closed (dispatch নয়)।
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import pr_ci_dispatch as dispatch  # noqa: E402

REPO = "Supremeai-bd/supremeai"
HEAD = "a" * 40


class Api:
    def __init__(self, labels=(), refuse=False, open_pulls=None, workflow_runs=None):
        self.pr = {"state": "open", "draft": False, "labels": [{"name": n} for n in labels],
                   "head": {"sha": HEAD, "ref": "feature/x", "repo": {"full_name": REPO}}}
        self.refuse, self.writes, self.reads = refuse, [], []
        self.open_pulls = open_pulls if open_pulls is not None else [self.pr]
        self.workflow_runs = workflow_runs or []

    def __call__(self, *args, payload=None, check=True):
        if args[0] == "-X":
            self.writes.append((args[2], payload))
            return None if self.refuse else {}
        self.reads.append(args[0])
        if args[0].endswith("/pulls/7"):
            return self.pr
        if "/pulls?" in args[0] and "state=open" in args[0]:
            return self.open_pulls
        if "/runs?" in args[0]:
            return {"workflow_runs": self.workflow_runs}
        raise AssertionError(args)


class Runner:
    def __init__(self, verdict=0):
        self.verdict, self.cmds = verdict, []

    def __call__(self, cmd):
        self.cmds.append(cmd[2:])
        return self.verdict if "--check-pr" in cmd else 0


def _triage(action="synchronize", *, verdict=0, held=False, labels=(), recovery=False, api=None, **kwargs):
    api = api or Api(labels)
    run = Runner(verdict)
    result = dispatch.triage(REPO, 7, HEAD, action, api=api, precheck=lambda repo, pr: {"held": held},
                             run=run, **kwargs)
    return result, api, run


@pytest.fixture(autouse=True)
def _recovery(monkeypatch):
    calls = []
    monkeypatch.setattr(dispatch, "resolve_recovery_jobs",
                        lambda repo, branch, labels, api: calls.append((branch, labels))
                        or {"recovery_mode": "hold:ci-failed" in labels})
    return calls


def test_rank1_gets_pr_mode_dispatch_by_default_runtime_saving():
    result, api, run = _triage(verdict=0)
    assert result == {"pr": 7, "held": False, "verdict": 0, "reason": "rank1", "action": "dispatched"}
    assert api.writes == [(f"repos/{REPO}/actions/workflows/unified-pipeline.yml/dispatches",
                           {"ref": "feature/x", "inputs": {"pr_number": "7", "pr_head_sha": HEAD}})]
    # Default: no parallel pre-run for rank-2 (runtime-saving); only rank-1 gets full CI.
    assert run.cmds[-1] == ["--live-queue", "--labels-repo", "supremeai", "--consolidate",
                            "--check-pr", "7", "--repo", "supremeai", "--sync-after-check"]


def test_rank2_prerun_dispatches_only_when_parallel_opted_in():
    result, api, run = _triage(verdict=3, parallel=True)
    assert result == {"pr": 7, "held": False, "verdict": 3, "reason": "rank2_prerun", "action": "dispatched"}
    assert api.writes == [(f"repos/{REPO}/actions/workflows/unified-pipeline.yml/dispatches",
                           {"ref": "feature/x", "inputs": {"pr_number": "7", "pr_head_sha": HEAD}})]
    assert run.cmds[-1] == ["--live-queue", "--labels-repo", "supremeai", "--parallel-ci", "--consolidate",
                            "--check-pr", "7", "--repo", "supremeai", "--sync-after-check"]


def test_waiting_pr_gets_no_run_at_all():
    result, api, _ = _triage(verdict=1)
    assert result["action"] == "waiting" and api.writes == []


@pytest.mark.parametrize("verdict", [2, 5, -1])
def test_unknown_queue_evidence_is_fail_closed(verdict):
    result, api, _ = _triage(verdict=verdict)
    assert result["action"] == "error" and result["verdict"] == verdict and api.writes == []


def test_admin_hold_dispatches_only_for_the_ai_review_and_skips_the_queue():
    result, api, run = _triage(held=True, verdict=1)
    assert result["reason"] == "admin_hold" and result["action"] == "dispatched"
    assert run.cmds == []  # বাংলা: hold PR queue-এর বাইরে — label সাফ/queue-check কিছুই নয়
    assert len(api.writes) == 1


def test_precheck_failure_is_an_error_not_ci():
    def boom(repo, pr):
        raise RuntimeError("api down")
    result = dispatch.triage(REPO, 7, HEAD, "opened", api=Api(), precheck=boom, run=Runner())
    assert result["action"] == "error" and result["detail"] == "RuntimeError"


def test_fix_push_on_a_failed_pr_clears_recovery_and_requeues_full_ci(_recovery):
    # বাংলা: আসল fix push (base-sync নয়) — recovery label সাফ করে সাধারণ queue path-এ ফেরে,
    # যাতে guardian-preflight skip deadlock (hold:ci-failed আটকে থাকা) আর না হয়।
    result, api, run = _triage(labels=["hold:ci-failed"], verdict=0)
    assert result["reason"] == "rank1" and result["action"] == "dispatched"
    assert run.cmds[0] == ["--clear-recovery-labels", "7", "--repo", "supremeai"]
    assert "--check-pr" in run.cmds[-1]
    assert _recovery == [("feature/x", {"hold:ci-failed"})]


def test_base_sync_push_on_a_failed_pr_keeps_recovery_mode(_recovery, monkeypatch):
    # বাংলা: update-branch/base-sync fix নয় — তখন recovery mode-ই থাকবে।
    monkeypatch.setattr(dispatch, "base_sync_only", lambda *a, **k: True)
    result, api, run = _triage(labels=["hold:ci-failed"], verdict=1)
    assert result["reason"] == "recovery" and result["action"] == "dispatched"
    assert run.cmds == []


def test_plain_fix_push_clears_recovery_labels_before_the_queue_check():
    _, _, run = _triage(verdict=0)
    assert run.cmds[0] == ["--clear-recovery-labels", "7", "--repo", "supremeai"]


@pytest.mark.parametrize("action", ["opened", "reopened", "ready_for_review", "edited"])
def test_other_events_neither_clear_labels_nor_use_recovery(action, _recovery):
    _, _, run = _triage(action, labels=["hold:ci-failed"], verdict=1)
    assert all("--clear-recovery-labels" not in cmd for cmd in run.cmds) and _recovery == []


def test_kill_switch_drops_the_parallel_rank2_lane():
    _, _, run = _triage(verdict=0, parallel=False)
    assert "--parallel-ci" not in run.cmds[-1]


def test_opened_pr_not_hard_blocked_when_another_pr_has_rank_goes_through_queue():
    # New policy: clean opened PR is queued (rank-2/waiting) instead of being hard-blocked.
    api = Api(open_pulls=[
        {"number": 7, "labels": []},
        {"number": 99, "labels": [{"name": "queue:rank-1"}]},
    ])
    result, _, run = _triage("opened", verdict=1, api=api)
    assert result["action"] == "waiting"
    assert result["reason"] == "waiting"
    assert run.cmds[-1][:5] == ["--live-queue", "--labels-repo", "supremeai", "--consolidate", "--check-pr"]


def test_opened_pr_dispatches_when_queue_says_rank1():
    api = Api(open_pulls=[
        {"number": 7, "labels": []},
        {"number": 99, "labels": [{"name": "hold:ci-failed"}]},
    ])
    result, api, run = _triage("opened", verdict=0, api=api)
    assert result["action"] == "dispatched"
    assert result["reason"] == "rank1"


def test_opened_pr_blocked_when_conflict_with_main():
    api = Api()
    api.pr["mergeable"] = False
    api.pr["mergeable_state"] = "dirty"
    result, _, run = _triage("opened", verdict=0, api=api)
    assert result["action"] == "blocked"
    assert result["reason"] == "merge_conflict_with_main"
    assert result["conflict_main"] is True
    assert run.cmds == []
    assert api.writes == []


def test_moved_head_is_never_dispatched():
    api = Api()
    api.pr["head"]["sha"] = "b" * 40
    result, _, _ = _triage(api=api)
    assert result["action"] == "skip:head_moved" and api.writes == []


@pytest.mark.parametrize(("result", "code"), [
    ({"action": "dispatched", "verdict": 0}, 0), ({"action": "waiting", "verdict": 1}, 0),
    ({"action": "skip:fork", "verdict": 0}, 0), ({"action": "error", "verdict": 2}, 2),
    ({"action": "error", "verdict": None}, 1),
])
def test_main_exit_codes(monkeypatch, result, code):
    monkeypatch.setattr(dispatch, "triage", lambda *a, **k: {"pr": 7, **result})
    assert dispatch.main(["--repo", REPO, "--pr", "7", "--head-sha", HEAD, "--action", "opened"]) == code
