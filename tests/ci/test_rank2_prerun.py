"""বাংলা (#2220 ধাপ ৩): শুধু Rank-2 আগেভাগে full CI পায়; queue-advance তাকে জাগায়, কখনো merge নয়।

চুক্তি:
  * `parallel_ci_allowed` — সুস্থ Rank-1-এর ঠিক পরের সুস্থ PR-ই একমাত্র; Rank-3+ WAITING; Rank-1 লাল/held হলে
    পরের জোড়া এগোয়; `blocked` থাকলে কেউ নয়।
  * `prerun_plan` — head main-এর পেছনে → update-branch (পুরনো base-এর rerun guardian-এ লাল হতো), নইলে WAITING
    run rerun; চলমান/আগেই সবুজ/লাল/প্রমাণ-ঘাটতি → কিছুই নয়।
  * `--wake-waiting` (trusted queue-advance) Rank-2-কে জাগায়; PR-context `--check-pr` কখনো নয়।
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / "scripts" / "ci"
sys.path.insert(0, str(CI))

import rank2_prerun as pre

HEALTHY = (set(), "MERGEABLE", False)
RED = (set(), "MERGEABLE", True)
QUEUE3 = [{"repo": "supremeai", "pr": 9}, {"repo": "supremeai", "pr": 7}, {"repo": "supremeai", "pr": 5}]


def _module():
    spec = importlib.util.spec_from_file_location("sync_pr_queue_labels", CI / "sync_pr_queue_labels.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("sync_pr_queue_labels", module)
    spec.loader.exec_module(module)
    return module


def _allowed(pr, meta=None, labels=None, entries=None):
    m = _module()
    m._stale_base_only = lambda repo, n: False
    cache = {("supremeai", e["pr"]): (meta or {}).get(e["pr"], HEALTHY) for e in (entries or QUEUE3)}
    pr_labels = {("supremeai", n): ls for n, ls in (labels or {}).items()}
    return m.parallel_ci_allowed([dict(e) for e in (entries or QUEUE3)], "supremeai", pr, pr_labels, cache)


def test_only_rank2_gets_the_pre_run_not_rank3():
    assert _allowed(7) is True
    assert _allowed(5) is False  # বাংলা: আগে সব সুস্থ PR পেত — main সরলেই আবার চলত (অপচয়)
    assert _allowed(9) is False  # বাংলা: Rank-1 নিজে parallel নয়, eligible (exit 0)


@pytest.mark.parametrize("case", ["red", "owner-hold", "conflict"])
def test_unhealthy_rank1_shifts_the_pair_down(case):
    meta = {9: RED} if case == "red" else {9: (set(), "CONFLICTING", False)} if case == "conflict" else {}
    labels = {9: ["hold:owner-review"]} if case == "owner-hold" else {}
    assert _allowed(5, meta, labels) is True and _allowed(7, meta, labels) is False


def test_an_unhealthy_rank2_is_skipped_and_blocked_stops_everything():
    assert _allowed(5, {7: RED}) is True
    entries = [dict(e) for e in QUEUE3]
    entries[1]["status"] = "blocked"
    assert _allowed(5, entries=entries) is False and _allowed(7, entries=entries) is False


def test_effective_head_is_unchanged_by_the_refactor():
    m = _module()
    m._stale_base_only = lambda repo, n: False
    cache = {("supremeai", 9): RED, ("supremeai", 7): HEALTHY, ("supremeai", 5): HEALTHY}
    assert m.effective_head(QUEUE3, "supremeai", {}, cache)["pr"] == 7
    assert m.rank2_head(QUEUE3, "supremeai", {}, cache)["pr"] == 5
    blocked = [{"repo": "supremeai", "pr": 9, "status": "blocked"}, *QUEUE3[1:]]
    assert m.effective_head(blocked, "supremeai", {}, cache) is None


PR = {"state": "open", "draft": False, "head": {"sha": "a" * 40}}
DONE = {"id": 41, "event": "pull_request", "head_sha": "a" * 40, "status": "completed", "conclusion": "success"}


def _job(conclusion):
    return [{"name": "PR Verification", "conclusion": conclusion}]


@pytest.mark.parametrize(("pr", "run", "jobs", "behind", "expected"), [
    (PR, DONE, _job("skipped"), 0, "rerun"),
    (PR, DONE, _job("skipped"), 3, "update_branch"),
    (PR, None, [], 2, "update_branch"),
    (PR, None, [], 0, "dispatch"),  # বাংলা (#2220 ধাপ ৪খ): WAITING run আর হয় না
    (PR, {"id": 41, "status": "in_progress"}, [], 0, "skip:running"),
    (PR, DONE, _job("success"), 3, "skip:already_verified"),
    (PR, DONE, _job("failure"), 0, "skip:ci_red"),
    (PR, {"id": 41, "status": "completed", "conclusion": "failure"}, [], 0, "skip:ci_red"),
    (PR, DONE, _job("skipped"), None, "skip:evidence_unavailable"),
    ({**PR, "draft": True}, DONE, _job("skipped"), 0, "skip:not_open_or_draft"),
    ({**PR, "state": "closed"}, DONE, _job("skipped"), 0, "skip:not_open_or_draft"),
])
def test_prerun_plan(pr, run, jobs, behind, expected):
    assert pre.prerun_plan(pr, run, jobs, behind) == expected


class FakeApi:
    def __init__(self, behind=0, verdict="skipped", fail_writes=False, explode=False):
        self.behind, self.verdict, self.fail_writes, self.explode = behind, verdict, fail_writes, explode
        self.writes: list[tuple] = []

    def __call__(self, *args, payload=None, check=True):
        if self.explode:
            raise RuntimeError("api down")
        if args[0] == "-X":
            self.writes.append((args[1], args[2], payload))
            return None if self.fail_writes else {}
        path = args[0]
        if "/compare/" in path:
            return {"behind_by": self.behind}
        if "/workflows/unified-pipeline.yml/runs" in path:
            return {"workflow_runs": [DONE]}
        if path.endswith("/jobs?per_page=100"):
            return {"jobs": _job(self.verdict)}
        return PR


def test_behind_rank2_is_updated_with_the_expected_head():
    api = FakeApi(behind=2)
    assert pre.prerun_rank2("Supremeai-bd/supremeai", 7, api=api) == "update_branch"
    assert api.writes == [("PUT", "repos/Supremeai-bd/supremeai/pulls/7/update-branch", {"expected_head_sha": "a" * 40})]


def test_current_rank2_reruns_its_waiting_run():
    api = FakeApi()
    assert pre.prerun_rank2("Supremeai-bd/supremeai", 7, api=api) == "rerun_full"
    assert api.writes == [("POST", "repos/Supremeai-bd/supremeai/actions/runs/41/rerun", None)]


@pytest.mark.parametrize(("api", "expected"), [
    (FakeApi(verdict="success"), "skip:already_verified"),
    (FakeApi(fail_writes=True), "rerun_refused"),
    (FakeApi(explode=True), "skip:error:RuntimeError"),
])
def test_idempotent_and_never_raises(api, expected):
    assert pre.prerun_rank2("Supremeai-bd/supremeai", 7, api=api) == expected
    assert not [w for w in api.writes if not api.fail_writes]


def test_dry_run_never_writes():
    api = FakeApi(behind=1)
    assert pre.prerun_rank2("Supremeai-bd/supremeai", 7, api=api, dry=True) == "dry:update_branch"
    assert api.writes == []


def test_wake_waiting_pre_runs_rank2_but_check_pr_never_does(monkeypatch, capsys):
    m = _module()
    entries = [dict(e) for e in QUEUE3]
    monkeypatch.setattr(m, "load_live_queue", lambda: [dict(e) for e in entries])
    monkeypatch.setattr(m, "_collect_open_prs", lambda repo: (
        {(repo, e["pr"]): [] for e in entries if repo == "supremeai"},
        {(repo, e["pr"]): "" for e in entries if repo == "supremeai"}))
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: HEALTHY)
    monkeypatch.setattr(m, "_stale_base_only", lambda repo, pr: False)
    monkeypatch.setattr(m, "wake_waiting_eligible_prs", lambda *a, **kw: [])
    calls: list[tuple] = []
    monkeypatch.setattr(m, "prerun_rank2", lambda repo, n, dry=False: calls.append((repo, n)) or "rerun_full")
    monkeypatch.setattr(sys, "argv", ["x", "--live-queue", "--wake-waiting", "--repo", "Supremeai-bd/supremeai"])
    assert m.main() == 0
    assert calls == [("Supremeai-bd/supremeai", 7)]
    assert "Rank-2 pre-run supremeai#7: rerun_full" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["x", "--live-queue", "--no-labels", "--parallel-ci", "--check-pr", "7"])
    assert m.main() == m.PARALLEL_CI_EXIT
    assert calls == [("Supremeai-bd/supremeai", 7)]  # বাংলা: PR context-এ write নয়
