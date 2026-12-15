"""Approval-loss fix (#2094 task A): owner Approve is never asked for twice.

বাংলা: Approve-এর রান concurrency-তে বাতিল/ব্যর্থ হলে আগে hold থেকে যেত আর owner-কে আবার Approve করতে হতো।
এখন (১) release job global queue lock-এ নেই — per-PR group, তাই অন্য queue job তাকে pending থেকে সরাতে পারে না;
(২) `reconcile` প্রতি approval-এর পর ও প্রতি main push/schedule-এ verified approval থাকা held PR ছাড়ে (fail-closed)।
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from queue_lock_support import QUEUE_LOCK, active_lock, squash
from test_owner_approval import REPO, FakeApi, _pr

from scripts.ci import owner_approval as oa
from scripts.ci import owner_approval_reconcile as rc

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def _jobs(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"]


def _approver(monkeypatch, approvers):
    monkeypatch.setattr(oa, "_current_approver", lambda repo, number, pr, api: approvers.get(number))


def test_reconcile_releases_only_verified_holds_and_wakes_once(monkeypatch):
    api = FakeApi([_pr(5, [oa.NEEDS_OWNER_REVIEW]), _pr(6, [oa.NEEDS_OWNER_REVIEW]), _pr(7, ["queue:rank-1"])])
    _approver(monkeypatch, {5: "paykaribazaronline"})
    wakes = []
    report = rc.reconcile(REPO, api=api, waker=lambda r: wakes.append(r) or True)
    assert report == {"released": [5], "waiting": [6], "error": [], "woke": [1]}
    assert (f"repos/{REPO}/issues/5/labels/hold%3Aowner-review", None) in api.writes("DELETE")
    assert not any("/issues/6/" in path for path, _ in api.writes("DELETE"))
    assert wakes == [REPO]
    assert not api.writes("PUT") and not api.writes("PATCH")  # কখনো merge/update নয়


def test_reconcile_without_releases_does_not_wake_unless_asked(monkeypatch):
    api = FakeApi([_pr(6, [oa.NEEDS_OWNER_REVIEW])])
    _approver(monkeypatch, {})
    assert rc.reconcile(REPO, api=api, waker=lambda r: pytest.fail("no release → no wake")) == {
        "released": [], "waiting": [6], "error": []}
    assert rc.reconcile(REPO, api=api, waker=lambda r: True, wake=True)["woke"] == [1]
    assert not api.writes("DELETE")


@pytest.mark.parametrize("kind", ["draft", "fork", "closed"])
def test_reconcile_ignores_drafts_forks_and_closed(monkeypatch, kind):
    pr = _pr(5, [oa.NEEDS_OWNER_REVIEW], draft=kind == "draft", state="closed" if kind == "closed" else "open")
    if kind == "fork":
        pr["head"]["repo"]["full_name"] = "someone/fork"
    api = FakeApi([pr])
    _approver(monkeypatch, {5: "paykaribazaronline"})
    assert rc.reconcile(REPO, api=api, waker=lambda r: pytest.fail("no wake"))["released"] == []
    assert not api.writes("DELETE")


def test_reconcile_head_change_or_evidence_failure_keeps_the_hold(monkeypatch):
    pr = _pr(5, [oa.NEEDS_OWNER_REVIEW])
    api = FakeApi([pr, _pr(6, [oa.NEEDS_OWNER_REVIEW])])

    def approver(repo, number, current, api):
        if number == 6:
            raise RuntimeError("evidence unavailable")
        pr["head"] = {**pr["head"], "sha": "f" * 40}  # বাংলা: প্রমাণের মাঝে নতুন push
        return "paykaribazaronline"

    monkeypatch.setattr(oa, "_current_approver", approver)
    real = api.__call__

    def snapshot(*args, **kwargs):  # প্রতি GET-এ নতুন কপি, যাতে head-বদল ধরা পড়ে
        out = real(*args, **kwargs)
        return {**out, "head": dict(out["head"])} if isinstance(out, dict) and "head" in out else out

    report = rc.reconcile(REPO, api=snapshot, waker=lambda r: pytest.fail("no wake"))
    assert report == {"released": [], "waiting": [], "error": [5, 6]}
    assert not api.writes("DELETE")


def test_approved_no_wake_releases_without_touching_the_queue_lock():
    api = FakeApi([_pr(5, [oa.NEEDS_OWNER_REVIEW])])
    result = oa.approved(REPO, 5, "SaifulHaqueNiloy", api=api, waker=lambda r: pytest.fail("wake নয়"), wake=False)
    assert result == {"released": True, "action": "queue_sync"}
    assert (f"repos/{REPO}/issues/5/labels/hold%3Aowner-review", None) in api.writes("DELETE")


# বাংলা (simplification ২০২৬-১৬-১২): অবসর — pr-queue-events/controller.yml মুছে গেছে; PR CI এখন ci-pr.yml।



def test_main_push_ops_reconcile_lost_approvals_before_bundling():
    steps = _jobs("_ci-queue-ops.yml")["auto-update-open-prs"]["steps"]
    runs = [step.get("run", "") for step in steps]
    rec = next(i for i, r in enumerate(runs) if "owner_approval.py reconcile" in r)
    bun = next(i for i, r in enumerate(runs) if "owner_approval.py bundle" in r)
    assert rec < bun and "|| echo" in runs[rec]


def test_cli_dispatches_reconcile(monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(rc, "reconcile", lambda repo, wake=False: seen.update(repo=repo, wake=wake) or {"released": []})
    assert oa.main(["reconcile", "--repo", REPO, "--wake"]) == 0
    assert seen == {"repo": REPO, "wake": True}
