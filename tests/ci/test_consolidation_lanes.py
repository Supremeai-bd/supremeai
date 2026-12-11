"""Consolidation lanes (owner decision 2026-12-11): green bundle only; red never; admin PR joins once approved.

বাংলা: সবুজ lane = Rank-1 বাদে conflict-মুক্ত সব সবুজ PR (owner-অনুমোদিত admin PR-সহ); লাল কখনো fold নয়;
অনুমোদনহীন/অজানা admin PR routine bundle-এ নয়; প্রতিটি বাদের কারণ log-এ। শুধু conflict এড়ানো বাধ্যতামূলক।
"""

from __future__ import annotations

import sys
from pathlib import Path

CI = Path(__file__).resolve().parents[2] / "scripts" / "ci"
sys.path.insert(0, str(CI))
import pr_queue_consolidation as pqc  # noqa: E402


def _entries(*prs: int) -> list[dict]:
    return [{"pr": pr, "repo": "supremeai", "status": "open"} for pr in prs]


def _meta(**extra) -> dict:
    return {"head": "feat/x", "fork": False, "draft": False, "author": "agent", "labels": [], "size": 1000,
            "mergeable": "MERGEABLE", "ci": "ok", "state": "OPEN", "base": "main", "admin": "routine", **extra}


def test_incident_2129_pending_red_host_no_longer_traps_an_approved_green_pr():
    """বাংলা: ১২-১১ 01:16 — #2135 rank-1, #2129 main-merge-এ pending (আগে নিজের কারণে লাল), #2131 অনুমোদিত সবুজ admin,
    #2134 pending, #2132 hold। আগে (2129←2131); এখন 2129 host নয়, 2131 নিজেই host (follower নেই → fold নয়)।"""
    meta = {2135: _meta(labels=["queue:rank-1"]), 2129: _meta(ci="pending"), 2131: _meta(admin="approved"),
            2134: _meta(ci="pending"), 2132: _meta(labels=["hold:owner-review"], admin="unknown")}
    skipped: dict[int, str] = {}
    assert pqc.plan_consolidation(_entries(2135, 2129, 2131, 2134, 2132), "supremeai", meta, skipped=skipped) == []
    assert skipped == {2129: "ci=pending", 2134: "ci=pending", 2132: "hold_label"}


def test_green_lane_takes_every_green_pr_including_owner_approved_admin_prs():
    meta = {1: _meta(), 2: _meta(), 3: _meta(admin="approved"), 4: _meta(), 5: _meta(admin="approved")}
    assert pqc.plan_consolidation(_entries(1, 2, 3, 4, 5), "supremeai", meta) == [(2, 3), (2, 4), (2, 5)]
    # বাংলা: অনুমোদিত admin PR host-ও হতে পারে (guard same-PR content provenance-এ approval বহাল রাখে)।
    meta[2] = _meta(admin="approved")
    assert pqc.plan_consolidation(_entries(1, 2, 3), "supremeai", meta) == [(2, 3)]


def test_red_and_unapproved_or_unknown_admin_prs_are_never_bundled():
    meta = {1: _meta(), 2: _meta(ci="failed"), 3: _meta(admin="pending"), 4: _meta(), 5: _meta(admin="unknown"),
            6: _meta(ci="stale"), 7: _meta(ci="unknown"), 8: _meta()}
    skipped: dict[int, str] = {}
    assert pqc.plan_consolidation(_entries(*range(1, 9)), "supremeai", meta, skipped=skipped) == [(4, 8)]
    assert skipped == {2: "ci=failed", 3: "admin=pending", 5: "admin=unknown", 6: "ci=stale", 7: "ci=unknown"}


def test_skip_reasons_cover_rank1_size_and_shared_monolith():
    meta = {1: _meta(labels=["queue:rank-1"]), 2: _meta(monolith_files=["scripts/ci/big.py"]),
            3: _meta(size=pqc.DIFF_LIMIT + 1), 4: _meta(monolith_files=["scripts/ci/big.py"]), 5: _meta()}
    skipped: dict[int, str] = {}
    assert pqc.plan_consolidation(_entries(1, 2, 3, 4, 5), "supremeai", meta, skipped=skipped) == [(2, 5)]
    assert skipped == {3: f"size={pqc.DIFF_LIMIT + 1}", 4: "same_monolith_as_#2"}
    skipped.clear()
    pqc.plan_consolidation([{"pr": 9, "repo": "supremeai"}, *_entries(1)], "supremeai", meta, skipped=skipped)
    assert skipped == {1: "rank-1"}


def test_collect_meta_sets_admin_lane_only_for_otherwise_eligible_prs(monkeypatch):
    monkeypatch.setattr(pqc, "main_commit_time", lambda _: None)
    rows = {2: "MERGEABLE", 3: "CONFLICTING"}
    monkeypatch.setattr(pqc, "_gh_json", lambda args: {
        "headRefName": "feat/a", "headRefOid": "a" * 40, "mergeable": rows[int(args[2])], "state": "OPEN",
        "baseRefName": "main", "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"}]})
    monkeypatch.setattr(pqc.subprocess, "check_output", lambda *a, **k: "diff")
    asked = []
    meta = pqc.collect_meta("supremeai", [2, 3], lane=lambda repo, pr, sha: asked.append(pr) or "approved")
    assert asked == [2] and meta[2]["admin"] == "approved" and meta[3]["admin"] == "unknown"
    assert not pqc.is_excluded(meta[2]) and pqc.exclusion_reason(meta[3]) == "mergeable=CONFLICTING"


class _Guard:
    def __init__(self, reasons, approval):
        self.reasons, self.approval = reasons, approval

    def admin_reasons(self, files, *, repo, head_sha, api):
        return self.reasons

    def owner_approval(self, pull, files, *, repo, head_sha, base_sha, api):
        return self.approval


def _lane(monkeypatch, guard, api):
    import types

    monkeypatch.setitem(sys.modules, "tiny_brain_pr_guard", guard)
    monkeypatch.setitem(sys.modules, "gh_transport", types.SimpleNamespace(owner_api=api))
    return pqc.admin_lane("supremeai", 7, "b" * 40)


def test_admin_lane_uses_the_trusted_guard_and_fails_closed(monkeypatch):
    def api(endpoint):
        if "/files" in endpoint:
            return [{"filename": ".github/workflows/x.yml"}]
        return {"object": {"sha": "c" * 40}} if "git/ref" in endpoint else {"number": 7}

    assert _lane(monkeypatch, _Guard([], None), api) == "routine"
    assert _lane(monkeypatch, _Guard(["x.yml: workflow"], "njelmedia via #2131"), api) == "approved"
    assert _lane(monkeypatch, _Guard(["x.yml: workflow"], None), api) == "pending"

    def broken(endpoint):
        raise RuntimeError("502")

    assert _lane(monkeypatch, _Guard([], None), broken) == "unknown"
    assert _lane(monkeypatch, _Guard([], None), lambda e: [{"filename": "f"}] * 100) == "unknown"  # ৩০০+ ফাইল
