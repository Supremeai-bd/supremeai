"""Owner hold/approve CLI contract — held PR-এর hold-label যাচাই (owner rule 2026-12-10).

বাংলা (fix(ci) #3169 Phase-1): queue_landing_hold.py সম্পূর্ণ কাটা গেছে (প্রোডাকশন-অরফান্ড —
একমাত্র ভোক্তা sync_pr_queue_labels-এর মৃত rerun_held_landing), তাই এই ফাইলের wake_landing/
landing-only-rerun টেস্টগুলোও অবসর গেল। থেকে গেল কেবল লাইভ চুক্তি: hold-ছাড়া-Approve-এর
আচরণ ও CLI-ফেইলের annotation। FakeApi/fixture test_owner_approval.py থেকে।
"""

from __future__ import annotations

import pytest

from ops.ci import owner_approval as oa
from test_owner_approval import REPO, FakeApi


def _pr(number, labels):
    return {"number": number, "state": "open", "draft": False, "user": {"login": "SaifulHaqueNiloy"},
            "labels": [{"name": n} for n in labels], "mergeable_state": "clean", "changed_files": 1,
            "head": {"sha": f"{number:040d}", "ref": f"branch-{number}", "repo": {"full_name": REPO}},
            "base": {"sha": "m" * 40, "ref": "main"}}


def test_hold_is_skipped_when_the_owner_already_approved_this_change(monkeypatch):
    """বাংলা (মালিকের নিয়ম): hold-এর আগেই Approve থাকলে (এবং নতুন sensitive পরিবর্তন নেই) আবার hold নয়।"""
    monkeypatch.setattr(oa.guard, "_changed_files", lambda *a, **k: [{"filename": "x"}])
    monkeypatch.setattr(oa.guard, "owner_approval", lambda *a, **k: "paykaribazaronline")
    api = FakeApi([_pr(5, ["queue:rank-2"])])
    assert oa.hold(REPO, 5, ["x: gate"], api=api, do_bundle=False) == {
        "held": False, "reason": "already_approved", "approved_by": "paykaribazaronline"}
    assert not api.writes("POST") and not api.writes("DELETE")


@pytest.mark.parametrize("approval", [None, "", RuntimeError("evidence down")])
def test_hold_still_happens_without_verified_approval(monkeypatch, approval):
    monkeypatch.setattr(oa.guard, "_changed_files", lambda *a, **k: [{"filename": "x"}])

    def owner_approval(*a, **k):
        if isinstance(approval, Exception):
            raise approval
        return approval

    monkeypatch.setattr(oa.guard, "owner_approval", owner_approval)
    api = FakeApi([_pr(5, ["queue:rank-2"])])
    assert oa.hold(REPO, 5, ["x: gate"], api=api, do_bundle=False)["held"] is True
    assert (f"repos/{REPO}/issues/5/labels", {"labels": [oa.NEEDS_OWNER_REVIEW]}) in api.writes("POST")


def test_approve_on_a_hold_free_pr_is_a_clean_noop():
    """বাংলা (#3169 Phase-1, মৃত #2057-শাখার বদলে): কোনো hold-লেবেল নেই → Approve কিছুই ছাড়ে না।"""
    api = FakeApi([_pr(6, [])])
    assert oa.approved(REPO, 6, "paykaribazaronline", api=api, waker=lambda r: True) == {
        "released": False, "reason": "no_owner_hold"}
    assert not api.writes("DELETE") and not api.writes("POST")


def test_hold_cli_failure_is_an_annotated_red_not_a_bare_exit_code(monkeypatch, capsys):
    """বাংলা (#2057/#2055): job log পড়া না গেলেও annotation-এ operation+status দেখা যায়; তবু fail-closed।"""
    def boom(*a, **k):
        raise oa.GitHubAPIError(("-X", "POST", f"repos/{REPO}/issues/5/labels"), "HTTP 403", status=403)

    monkeypatch.setattr(oa, "hold", boom)
    monkeypatch.setenv("ADMIN_REASONS", '["x"]')
    assert oa.main(["hold", "--pr", "5", "--repo", REPO]) == 1
    out = capsys.readouterr().out
    assert "::error::Owner hold publication failed" in out and "POST:labels status=403" in out


def test_hold_cli_no_bundle_flag_reaches_hold(monkeypatch):
    seen = []
    monkeypatch.setattr(oa, "hold", lambda repo, pr, reasons, do_bundle=True: seen.append(do_bundle) or {"held": True})
    assert oa.main(["hold", "--pr", "5", "--repo", REPO, "--no-bundle"]) == 0
    assert oa.main(["hold", "--pr", "5", "--repo", REPO]) == 0
    assert seen == [False, True]
