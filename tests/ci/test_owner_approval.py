"""Owner-approval lane (#1420): out-of-queue hold, single bundle, release on owner Approve."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from ops.ci import owner_approval as oa

ROOT = Path(__file__).resolve().parents[2]

REPO = "Supremeai-bd/supremeai"
MAIN = "m" * 40


def _pr(number, labels=(), *, author="paykaribazaronline", base=MAIN, draft=False, state="open"):
    return {"number": number, "state": state, "draft": draft, "user": {"login": author},
            "labels": [{"name": n} for n in labels], "mergeable_state": "clean",
            "head": {"sha": f"{number:040d}", "ref": f"branch-{number}", "repo": {"full_name": REPO}},
            "base": {"sha": base, "ref": "main"}}


class FakeApi:
    def __init__(self, prs, runs=None, comments=None):
        self.prs = {p["number"]: p for p in prs}
        self.runs = runs or {}
        self.comments = comments or []
        self.calls: list[tuple] = []

    def __call__(self, *args, payload=None, check=True):
        self.calls.append((args, payload))
        if args[0] == "-X":
            return {}
        endpoint = args[0]
        if endpoint.startswith(f"repos/{REPO}/issues?"):
            return [{"number": n, "pull_request": {}} for n, p in self.prs.items()
                    if oa.NEEDS_OWNER_REVIEW in oa._labels(p)]
        if endpoint.startswith(f"repos/{REPO}/pulls/"):
            return self.prs[int(endpoint.rsplit("/", 1)[-1])]
        if endpoint.endswith("/comments?per_page=100"):
            return self.comments
        if endpoint == f"repos/{REPO}/git/ref/heads/main":
            return {"object": {"sha": MAIN}}
        if "/actions/workflows/" in endpoint:
            status = (self.runs.get("statuses") or ["completed"])[0]
            return ({"workflow_runs": [{"id": 7, "event": "pull_request", "head_sha": "5" * 40, "status": status}]}
                    if self.runs else {"workflow_runs": []})
        if endpoint == f"repos/{REPO}/actions/runs/7":
            statuses = self.runs.get("statuses") or ["completed"]
            if len(statuses) > 1:
                statuses.pop(0)
            return {"id": 7, "status": statuses[0]}
        if endpoint.endswith("/jobs?per_page=100"):
            return {"jobs": self.runs.get("jobs", [])}
        raise AssertionError(endpoint)

    def writes(self, method):
        return [(args[2], payload) for args, payload in self.calls if args[:2] == ("-X", method)]


def test_hold_labels_out_of_queue_drops_rank_and_explains():
    api = FakeApi([_pr(5, ["queue:rank-1"])])
    result = oa.hold(REPO, 5, ["render.yaml: deploy"], api=api, folder=lambda *a: "merged")
    assert result["held"] is True
    assert (f"repos/{REPO}/issues/5/labels", {"labels": [oa.NEEDS_OWNER_REVIEW]}) in api.writes("POST")
    assert (f"repos/{REPO}/issues/5/labels/queue%3Arank-1", None) in api.writes("DELETE")
    body = next(p["body"] for path, p in api.writes("POST") if path.endswith("/comments"))
    assert "render.yaml: deploy" in body and "@SaifulHaqueNiloy".lower() in body.lower()
    assert "@paykaribazaronline" not in body  # the PR author is never asked to approve their own PR


def test_hold_comment_never_asks_the_pr_author_to_approve():
    api = FakeApi([_pr(5, [], author="SaifulHaqueNiloy")])
    oa.hold(REPO, 5, ["render.yaml: deploy"], api=api, folder=lambda *a: "merged", do_bundle=False)
    body = next(p["body"] for path, p in api.writes("POST") if path.endswith("/comments"))
    assert "@saifulhaqueniloy" not in body.lower() and "@paykaribazaronline" in body and "@njelmedia" in body


def test_several_admin_prs_fold_into_the_oldest_one():
    prs = [_pr(9, [oa.NEEDS_OWNER_REVIEW]), _pr(4, [oa.NEEDS_OWNER_REVIEW]), _pr(6, [oa.NEEDS_OWNER_REVIEW])]
    folded = []
    api = FakeApi(prs)
    report = oa.bundle(REPO, api=api, folder=lambda repo, ref, n, tok: folded.append((ref, n)) or "merged",
                       checker=lambda *a, **k: {"held": True})
    assert folded == [("branch-4", 6), ("branch-4", 9)]
    assert report["folded"] == [6, 9]
    closed = [path for path, p in api.writes("PATCH") if p == {"state": "closed"}]
    assert closed == [f"repos/{REPO}/pulls/6", f"repos/{REPO}/pulls/9"]


def test_bundle_skips_needs_fix_drafts_and_single_prs():
    prs = [_pr(4, [oa.NEEDS_OWNER_REVIEW]), _pr(6, [oa.NEEDS_OWNER_REVIEW, "hold:needs-fix"]),
           _pr(8, [oa.NEEDS_OWNER_REVIEW], draft=True)]
    report = oa.bundle(REPO, api=FakeApi(prs), folder=lambda *a: (_ for _ in ()).throw(AssertionError("no fold")),
                       checker=lambda *a, **k: {"held": True})
    assert report == {"folded": [], "conflict": [], "error": []}


def test_fold_conflict_keeps_the_pr_open_for_its_own_approval():
    api = FakeApi([_pr(4, [oa.NEEDS_OWNER_REVIEW]), _pr(6, [oa.NEEDS_OWNER_REVIEW])])
    report = oa.bundle(REPO, api=api, folder=lambda *a: "conflict", checker=lambda *a, **k: {"held": True})
    assert report["conflict"] == [6]
    assert not [p for _, p in api.writes("PATCH") if p == {"state": "closed"}]


VERIFIED = {"id": 70, "name": "PR Verification", "status": "completed", "conclusion": "success"}


def test_owner_approval_releases_hold_and_never_reruns_itself_only_wakes_rank1():
    """বাংলা (মালিকের নিয়ম, ২০২৬-১২-১০): pass করা PR approval/rank-এর অপেক্ষায় — Rank 1 না হওয়া পর্যন্ত rerun নয়।
    approve নিজে কোনো job/run rerun করে না; শুধু Rank-1 waker (আসল Rank-1 হলেই landing/update)।"""
    woke: list[str] = []
    api = FakeApi([_pr(5, [oa.NEEDS_OWNER_REVIEW])],
                  runs={"jobs": [VERIFIED, {"id": 77, "name": oa.LANDING_JOB, "status": "completed",
                                            "conclusion": "success"}]})
    result = oa.approved(REPO, 5, "ziaulhaquezia01", api=api, waker=lambda r: woke.append(r) or True)
    assert result == {"released": True, "action": "wake_rank1"} and woke == [REPO]
    assert (f"repos/{REPO}/issues/5/labels/hold%3Aowner-review", None) in api.writes("DELETE")
    assert not [path for path, _ in api.writes("POST") if path.endswith("/rerun")]
    assert not api.writes("PUT")


@pytest.mark.parametrize("jobs,plan", [
    ([VERIFIED, {"id": 9, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "success"}], ("job", 9)),
    ([VERIFIED, {"id": 9, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "failure"}], ("job", 9)),
    ([VERIFIED, {"id": 9, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "skipped"}], ("run", None)),
    ([dict(VERIFIED, conclusion="skipped"),
      {"id": 9, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "skipped"}], ("run", None)),
    ([dict(VERIFIED, conclusion="failure"),
      {"id": 9, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "skipped"}], ("none", None)),
    ([dict(VERIFIED, conclusion="cancelled"),
      {"id": 9, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "skipped"}], ("none", None)),
    ([VERIFIED, {"id": 9, "name": oa.LANDING_JOB, "status": "in_progress", "conclusion": None}], ("none", None)),
    ([dict(VERIFIED, status="in_progress"),
      {"id": 9, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "success"}], ("none", None)),
    # verify আছে কিন্তু landing নেই — অসম্পূর্ণ/অচেনা অবস্থা; অন্ধ rerun নয়
    ([VERIFIED], ("none", None)),
    # landing আছে কিন্তু verify নেই (ভাঙা/আংশিক run) — verification হয়নি, তাই full run দরকার
    ([{"id": 9, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "success"}], ("run", None)),
    # admin-held light run: verify/landing দুটোই তৈরি হয়নি — approval-এর পর full CI দরকার
    ([], ("run", None)),
])
def test_landing_rerun_plan_reruns_full_ci_only_when_it_never_ran(jobs, plan):
    from ops.ci.queue_landing_hold import landing_rerun_plan

    assert landing_rerun_plan(jobs) == plan


def test_owner_approval_on_a_stale_base_never_updates_directly_only_wakes_rank1():
    """বাংলা (মালিকের নিয়ম): Approve-এর পর approved PR নিজে update হয় না — Rank-1 waker চলে;
    PR এখন Rank-1 হলে তবেই সেটা update হয়, নইলে নিজের পালার অপেক্ষা।"""
    woke: list[str] = []
    api = FakeApi([_pr(5, [oa.NEEDS_OWNER_REVIEW], base="o" * 40)])
    assert oa.approved(REPO, 5, "SaifulHaqueNiloy", api=api, waker=lambda r: woke.append(r) or True)["action"] == "wake_rank1"
    assert woke == [REPO] and not api.writes("PUT")
    api = FakeApi([_pr(6, [oa.NEEDS_OWNER_REVIEW], base="o" * 40)])
    assert oa.approved(REPO, 6, "SaifulHaqueNiloy", api=api, waker=lambda r: False)["action"] == "await_queue"
    assert not api.writes("PUT")


def test_author_or_unknown_reviewers_never_release():
    # The only exclusion is the PR author (owner decision 2026-12-09) — plus anyone outside the allowlist.
    for reviewer, author in (("paykaribazaronline", "paykaribazaronline"), ("random-user", "paykaribazaronline"),
                             ("itnjel", "itnjel"), ("SaifulHaqueNiloy", "SaifulHaqueNiloy")):
        api = FakeApi([_pr(5, [oa.NEEDS_OWNER_REVIEW], author=author)])
        assert oa.approved(REPO, 5, reviewer, api=api)["released"] is False
        assert not api.writes("DELETE")


def test_allowlisted_reviewer_releases_someone_elses_pr():
    api = FakeApi([_pr(5, [oa.NEEDS_OWNER_REVIEW], author="SaifulHaqueNiloy")])
    assert oa.approved(REPO, 5, "paykaribazaronline", api=api, waker=lambda r: True)["released"] is True


# বাংলা (simplification ২০২৬-১২-১৬): অবসর — pr-queue-events/controller.yml মুছে গেছে; PR CI এখন ci-pr.yml।


# বাংলা: PR আসামাত্র (full CI-র আগে) admin precheck — landing guard-এর একই SSOT।
def _precheck_api(monkeypatch, pr, reasons, approver=None):
    monkeypatch.setattr(oa.guard, "_changed_files", lambda *a, **k: [{"filename": "x"}])
    monkeypatch.setattr(oa.guard, "admin_reasons", lambda *a, **k: list(reasons))
    monkeypatch.setattr(oa.guard, "budget_reasons", lambda *a, **k: [])
    monkeypatch.setattr(oa.guard, "owner_approval", lambda *a, **k: approver)
    pr["changed_files"] = 1
    return FakeApi([pr])


def test_precheck_holds_early_before_heavy_ci(monkeypatch):
    """বাংলা (মালিকের নিয়ম ২০২৬-১২-১২, #2220): admin PR শুরুতেই hold — heavy CI Approve-এর পরে; bundle নয়।"""
    api = _precheck_api(monkeypatch, _pr(5, ["queue:rank-2"]), ["render.yaml: deploy"])
    result = oa.precheck(REPO, 5, api=api)
    assert result == {"admin": True, "held": True, "reasons": ["render.yaml: deploy"], "reason": "early_hold"}
    assert (f"repos/{REPO}/issues/5/labels", {"labels": [oa.NEEDS_OWNER_REVIEW]}) in api.writes("POST")
    assert (f"repos/{REPO}/issues/5/labels/queue%3Arank-2", None) in api.writes("DELETE")
    body = next(p["body"] for path, p in api.writes("POST") if path.endswith("/comments"))
    assert "Full CI এখনো চালানো হয়নি" in body and "AI PR Review" in body and "merge conflict" not in body
    assert oa.held_for_head(REPO, 5, _pr(5)["head"]["sha"], FakeApi([], comments=[{"body": body}]))
    assert not any("/issues?" in str(args[0]) for args, _ in api.calls)  # bundle নয়


def test_budget_overage_precheck_publishes_owner_hold(monkeypatch):
    reason = "core/large.py: code_budget — MONOLITH_GREW"
    api = _precheck_api(monkeypatch, _pr(5), [])
    monkeypatch.setattr(oa.guard, "budget_reasons", lambda *a, **k: [reason])

    result = oa.precheck(REPO, 5, api=api)

    assert result == {"admin": True, "held": True, "reasons": [reason], "reason": "early_hold"}
    assert (f"repos/{REPO}/issues/5/labels", {"labels": [oa.NEEDS_OWNER_REVIEW]}) in api.writes("POST")
    body = next(payload["body"] for path, payload in api.writes("POST") if path.endswith("/comments"))
    assert reason in body and f"{oa.HOLD_HEAD_PREFIX}{_pr(5)['head']['sha']} -->" in body


def test_authorized_owner_approval_releases_budget_hold(monkeypatch):
    reason = "core/large.py: code_budget — MONOLITH_GREW"
    api = _precheck_api(monkeypatch, _pr(5, [oa.NEEDS_OWNER_REVIEW]), [], approver="itnjel")
    monkeypatch.setattr(oa.guard, "budget_reasons", lambda *a, **k: [reason])

    result = oa.precheck(REPO, 5, api=api)

    assert result == {"admin": True, "held": False, "approved_by": "itnjel"}
    assert (f"repos/{REPO}/issues/5/labels/hold%3Aowner-review", None) in api.writes("DELETE")


def test_precheck_early_hold_flags_a_merge_conflict(monkeypatch):
    pr = _pr(5)
    pr["mergeable"] = False
    api = _precheck_api(monkeypatch, pr, ["render.yaml: deploy"])
    assert oa.precheck(REPO, 5, api=api)["held"] is True
    body = next(p["body"] for path, p in api.writes("POST") if path.endswith("/comments"))
    assert "merge conflict" in body


def test_precheck_keeps_the_hold_for_the_same_reviewed_head(monkeypatch):
    """একই head আগেই CI+review শেষে hold-এ: rerun-এ hold সরালে queue ↔ hold লুপ হতো।"""
    pr = _pr(5, [oa.NEEDS_OWNER_REVIEW])
    api = _precheck_api(monkeypatch, pr, ["render.yaml: deploy"])
    api.comments = [{"body": oa.hold_comment(["x"], {"itnjel"}, head_sha=pr["head"]["sha"])}]
    result = oa.precheck(REPO, 5, api=api)
    assert result["held"] is True and result["reason"] == "awaiting_owner_review_same_head"
    assert not api.writes("DELETE") and not api.writes("POST")


# ── Collective AI verdict (owner 2026-12-21): tiny AI + LLM panel decide admin need ──

def _ai_comment(head_sha, recommendation="MERGE"):
    from ops.ci import ai_pr_review as review

    marker = review.data_marker(
        "d1", {"recommendation": recommendation, "value": 80, "security_risk": 5},
        "vendor/model-a", None, "",
        final={"recommendation": recommendation, "overrides": [], "risks": []},
        head=head_sha,
    )
    return {"user": {"login": "github-actions[bot]"}, "body": f"### 🤖 AI PR Review\n{marker}\npanel"}


def test_ai_collective_safe_releases_the_auto_hold(monkeypatch):
    """auto-hold + fresh panel MERGE → admin hold নয়; লেবেলও সরে যায় (সবুজ CI-র পথ)।"""
    pr = _pr(5, [oa.NEEDS_OWNER_REVIEW])
    api = _precheck_api(monkeypatch, pr, ["ops/ci/x.py: gate"])
    api.comments = [{"body": oa.hold_comment(["x"], set(), head_sha=pr["head"]["sha"])},
                    _ai_comment(pr["head"]["sha"], "MERGE")]
    result = oa.precheck(REPO, 5, api=api)
    assert result["admin"] is False and result["held"] is False
    assert result["reason"] == "ai_collective_safe"
    assert result["ai"]["verdict"] == "safe"
    assert (f"repos/{REPO}/issues/5/labels/hold%3Aowner-review", None) in api.writes("DELETE")
    assert not [p for p, _ in api.writes("POST") if p.endswith("/comments")]


def test_ai_collective_risky_keeps_the_admin_hold(monkeypatch):
    """panel CHANGES = regression/security আশঙ্কা → admin manually approve হই একমাত্র পথ।"""
    pr = _pr(5, [oa.NEEDS_OWNER_REVIEW])
    api = _precheck_api(monkeypatch, pr, ["ops/ci/x.py: gate"])
    api.comments = [{"body": oa.hold_comment(["x"], set(), head_sha=pr["head"]["sha"])},
                    _ai_comment(pr["head"]["sha"], "CHANGES")]
    result = oa.precheck(REPO, 5, api=api)
    assert result["held"] is True
    assert result["reason"] == "awaiting_owner_review_same_head"
    assert not api.writes("DELETE")


def test_ai_collective_safe_skips_the_first_hold_entirely(monkeypatch):
    """নতুন gate-PR (label নেই) + fresh MERGE → প্রথম ধাপেই hold লাগে না।"""
    pr = _pr(5)
    api = _precheck_api(monkeypatch, pr, ["ops/ci/x.py: gate"])
    api.comments = [_ai_comment(pr["head"]["sha"], "MERGE")]
    result = oa.precheck(REPO, 5, api=api)
    assert result["reason"] == "ai_collective_safe" and result["held"] is False
    assert not [p for p, _ in api.writes("POST")]  # না label, না hold-মন্তব্য


def test_ai_verdict_missing_or_stale_fails_closed_to_hold(monkeypatch):
    """verdict অনুপস্থিত/পুরনো head → আগের মতোই early hold (fail-closed, admin manual)।"""
    for comments in ([], [_ai_comment("f" * 40, "MERGE")]):
        pr = _pr(5)
        api = _precheck_api(monkeypatch, pr, ["ops/ci/x.py: gate"])
        api.comments = comments
        result = oa.precheck(REPO, 5, api=api)
        assert result["held"] is True and result["reason"] == "early_hold"
        assert (f"repos/{REPO}/issues/5/labels", {"labels": [oa.NEEDS_OWNER_REVIEW]}) in api.writes("POST")


def test_unverified_bridge_pr_never_released_by_ai_safe_verdict(monkeypatch):
    """bridge = identity risk; AIরায় MERGE হলেও admin hold অক্ষত থাকে।"""
    pr = _pr(5)
    pr["head"]["ref"] = "bridge/sync-bot"
    api = _precheck_api(monkeypatch, pr, ["render.yaml: deploy"])
    api.comments = [_ai_comment(pr["head"]["sha"], "MERGE")]
    result = oa.precheck(REPO, 5, api=api)
    assert result["held"] is True
    assert "bridge_submitter_unverified" in result["reasons"]


@pytest.mark.parametrize("comment", ["other_head", "legacy_no_head", "none"])
def test_new_commit_keeps_the_hold_and_moves_the_comment_to_the_new_head(monkeypatch, comment):
    pr = _pr(5, [oa.NEEDS_OWNER_REVIEW])
    api = _precheck_api(monkeypatch, pr, ["render.yaml: deploy"])
    api.comments = {"other_head": [{"id": 9, "body": oa.hold_comment(["x"], set(), head_sha="f" * 40)}],
                    "legacy_no_head": [{"id": 9, "body": oa.hold_comment(["x"], set())}],
                    "none": []}[comment]
    result = oa.precheck(REPO, 5, api=api)
    assert result["held"] is True and result["reason"] == "early_hold"
    assert not api.writes("DELETE") and not [p for p, _ in api.writes("POST") if p.endswith("/labels")]
    bodies = [b["body"] for _, b in api.writes("PATCH") + api.writes("POST")]
    assert any(f"{oa.HOLD_HEAD_PREFIX}{pr['head']['sha']} -->" in body for body in bodies)


def test_precheck_does_not_hold_when_approval_lands_mid_hold(monkeypatch):
    api = _precheck_api(monkeypatch, _pr(5), ["render.yaml: deploy"])
    monkeypatch.setattr(oa, "_current_approver", lambda *a: "itnjel")
    result = oa.precheck(REPO, 5, api=api)
    assert result["held"] is False and result["reason"] == "already_approved" and not api.writes("POST")


def test_landing_hold_records_its_head_and_points_to_the_ai_review():
    api = FakeApi([_pr(5, ["queue:rank-1"])])
    oa.hold(REPO, 5, ["render.yaml: deploy"], api=api, do_bundle=False)
    body = next(p["body"] for path, p in api.writes("POST") if path.endswith("/comments"))
    assert f"{oa.HOLD_HEAD_PREFIX}{_pr(5)['head']['sha']} -->" in body
    assert "CI সবুজ" in body and "AI PR Review" in body and "Approve অথবা Close" in body
    assert oa.held_for_head(REPO, 5, _pr(5)["head"]["sha"], FakeApi([], comments=[{"body": body}]))
    assert not oa.held_for_head(REPO, 5, "", FakeApi([], comments=[{"body": body}]))


def test_precheck_releases_stale_hold_and_respects_existing_approval(monkeypatch):
    api = _precheck_api(monkeypatch, _pr(5, [oa.NEEDS_OWNER_REVIEW]), [])
    assert oa.precheck(REPO, 5, api=api) == {"admin": False, "held": False}
    assert (f"repos/{REPO}/issues/5/labels/hold%3Aowner-review", None) in api.writes("DELETE")
    api = _precheck_api(monkeypatch, _pr(6), ["render.yaml: deploy"], approver="itnjel")
    assert oa.precheck(REPO, 6, api=api)["held"] is False and not api.writes("POST")


def test_approval_of_an_early_held_pr_still_never_reruns_directly():
    api = FakeApi([_pr(5, [oa.NEEDS_OWNER_REVIEW])],
                  runs={"jobs": [dict(VERIFIED, conclusion="skipped"),
                                 {"id": 77, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "skipped"}]})
    assert oa.approved(REPO, 5, "itnjel", api=api, waker=lambda r: False)["action"] == "await_queue"
    assert not [path for path, _ in api.writes("POST") if path.endswith("/rerun")]


def test_precheck_provenance_approval_releases_hold_and_says_who(monkeypatch):
    """বাংলা (খ): public owner-এর Approve-এ auto-sync PR — hold নয়, "approved by X via public#N" মন্তব্য।"""
    api = _precheck_api(monkeypatch, _pr(8, [oa.NEEDS_OWNER_REVIEW, "auto-sync"]), ["render.yaml: deploy"],
                        approver="itnjel via supremeai-public#570")
    result = oa.precheck(REPO, 8, api=api)
    assert result == {"admin": True, "held": False, "approved_by": "itnjel via supremeai-public#570"}
    assert (f"repos/{REPO}/issues/8/labels/hold%3Aowner-review", None) in api.writes("DELETE")
    body = next(p["body"] for path, p in api.writes("POST") if path.endswith("/comments"))
    assert oa.PROVENANCE_MARKER in body and "approved by itnjel via supremeai-public#570" in body


@pytest.mark.parametrize("failure", ["label", "rank", "comment_read", "comment_write"])
def test_hold_publication_failure_is_not_reported_as_success(failure):
    """বাংলা: 403/লেবেল-লেখা ব্যর্থ হলে held-success নয়; reviewer-কে অদৃশ্য hold নয়।"""
    base = FakeApi([_pr(5, ["queue:rank-1"])])

    def api(*args, payload=None, check=True):
        endpoint = args[2] if args[0] == "-X" else args[0]
        fails = ((failure == "label" and args[:2] == ("-X", "POST") and endpoint.endswith("/labels"))
                 or (failure == "rank" and args[:2] == ("-X", "DELETE"))
                 or (failure == "comment_read" and "/comments?" in endpoint)
                 or (failure == "comment_write" and args[:2] == ("-X", "POST") and endpoint.endswith("/comments")))
        if fails:
            if check:
                raise RuntimeError("fixture forbidden")
            return None
        return base(*args, payload=payload, check=check)

    with pytest.raises(RuntimeError):
        oa.hold(REPO, 5, ["protected"], api=api, do_bundle=False)


def test_hold_label_is_written_before_rank_is_removed():
    """বাংলা: আংশিক failure-তেও owner-hold আগে দৃশ্যমান; rank cleanup পরে।"""
    api = FakeApi([_pr(5, ["queue:rank-1"])])
    oa.hold(REPO, 5, ["protected"], api=api, do_bundle=False)
    mutations = [args[:2] for args, _ in api.calls if args[0] == "-X"]
    assert mutations[:2] == [("-X", "POST"), ("-X", "DELETE")]


def test_precheck_cli_failure_blocks_instead_of_releasing_hold(monkeypatch, tmp_path, capsys):
    """বাংলা: evidence/write failure-এ held=true/exit1; কোনো fail-open eligible নয়।"""
    import json

    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))

    def unavailable(*args, **kwargs):
        raise RuntimeError("fixture unavailable")

    monkeypatch.setattr(oa, "precheck", unavailable)
    assert oa.main(["precheck", "--repo", REPO, "--pr", "5"]) == 1
    assert output.read_text().strip() == "held=true"
    result = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert result["admin"] is None and result["held"] is True
    assert result["reason"] == "precheck_unavailable"


def test_precheck_has_only_metadata_write_permission_on_trusted_base():
    """Bangla (queue retired): preflight is read-only now - PR hold publication lives in ci-pr.yml/MCP."""
    jobs = yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))["jobs"]
    job = jobs["resolve-execution-tier"]
    # Runner-health selection uses read-only Actions metadata (actions: read).
    assert job["permissions"] == {"contents": "read", "actions": "read"}
    checkout = job["steps"][0]
    assert "ref" not in checkout["with"]
    assert not any(s.get("id") in ("admin-precheck", "queue-check", "pr-ctx") for s in job["steps"])


def test_failed_owner_hold_release_never_reruns_landing():
    """বাংলা: অনুমোদন থাকলেও actual hold removal ব্যর্থ হলে release-success/rerun নয়।"""
    base = FakeApi([_pr(5, [oa.NEEDS_OWNER_REVIEW])])

    def api(*args, payload=None, check=True):
        if args[:2] == ("-X", "DELETE"):
            if check:
                raise RuntimeError("fixture forbidden")
            return None
        return base(*args, payload=payload, check=check)

    with pytest.raises(RuntimeError):
        oa.approved(REPO, 5, "itnjel", api=api)
    assert not base.writes("POST")


@pytest.mark.parametrize("args,operation", [
    (("-X", "POST", f"repos/{REPO}/issues/5/labels"), "POST:labels"),
    (("-X", "PATCH", f"repos/{REPO}/issues/comments/7"), "PATCH:comments"),
    ((f"repos/{REPO}/pulls/5/reviews?per_page=100",), "GET:reviews"),
])
def test_api_failure_reports_safe_operation_status_not_response_secrets(monkeypatch, args, operation):
    """বাংলা: suppressed stderr-র বদলে secret-free operation/status; raw response নয়।"""
    from types import SimpleNamespace

    monkeypatch.setattr(oa.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stdout="", stderr="sensitive_fixture gh: forbidden (HTTP 403)"))
    with pytest.raises(oa.GitHubAPIError) as caught:
        oa.gh(*args)
    assert operation in str(caught.value) and "403" in str(caught.value)
    assert "sensitive_fixture" not in str(caught.value) and REPO not in str(caught.value)
    assert oa.gh(*args, check=False) is None


def test_precheck_cli_api_failure_publishes_safe_diagnostic_and_stays_closed(monkeypatch, tmp_path, capsys):
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))

    def unavailable(*args, **kwargs):
        raise oa.GitHubAPIError(("-X", "POST", "repos/private/issues/5/labels"),
                                "secret_fixture (HTTP 403)")

    monkeypatch.setattr(oa, "precheck", unavailable)
    assert oa.main(["precheck", "--repo", REPO, "--pr", "5"]) == 1
    text = capsys.readouterr().out
    assert "POST:labels" in text and "403" in text
    assert "secret_fixture" not in text and "repos/private" not in text
    assert output.read_text().strip() == "held=true"


def test_api_failure_unknown_status_does_not_echo_transport_detail():
    error = oa.GitHubAPIError(("repos/private/pulls/5",), "sensitive transport detail")
    assert "GET:api" in str(error) and "unknown" in str(error)
    assert "sensitive" not in str(error)


def test_precheck_releases_same_pr_verified_approval_not_only_public_provenance(monkeypatch):
    api = _precheck_api(monkeypatch, _pr(8, [oa.NEEDS_OWNER_REVIEW, "hold:needs-fix"]),
                        ["render.yaml: deploy"], approver="itnjel")
    assert oa.precheck(REPO, 8, api=api) == {"admin": True, "held": False, "approved_by": "itnjel"}
    # বাংলা (#2049): hold সরানোর সময় তার **সব নাম** সাফ হয় — ক্যানন আগে, তারপর retired
    # ভাইব্রেট। নইলে ফিল্ডে বসে থাকা পুরনো নাম পরের রানে আবার hold হয়ে ফিরে আসত।
    assert api.writes("DELETE") == [
        (f"repos/{REPO}/issues/8/labels/hold%3Aowner-review", None),
        (f"repos/{REPO}/issues/8/labels/queue%3Aneeds-owner-review", None),
    ]
    assert not api.writes("POST")


def test_bundle_provenance_comment_does_not_claim_public_origin(monkeypatch):
    api = _precheck_api(monkeypatch, _pr(8, [oa.NEEDS_OWNER_REVIEW]), ["render.yaml: deploy"],
                        approver=f"itnjel via {REPO}#7")
    assert oa.precheck(REPO, 8, api=api)["held"] is False
    body = next(p["body"] for path, p in api.writes("POST") if path.endswith("/comments"))
    assert f"via {REPO}#7" in body and "admin-sensitive" in body
    assert "public-এ" not in body


def test_hold_comment_only_requires_new_approval_for_new_sensitive_changes():
    text = oa.hold_comment(["render.yaml: deploy"], {"itnjel"})
    assert "নতুন sensitive পরিবর্তনে লাগবে" in text
    assert "নতুন commit এলে (main merge বাদে) আবার Approve" not in text


def test_existing_main_push_bundle_path_recovers_even_a_single_approved_hold(monkeypatch):
    api = _precheck_api(monkeypatch, _pr(8, [oa.NEEDS_OWNER_REVIEW]), ["render.yaml: deploy"],
                        approver=f"itnjel via {REPO}#7")
    wakes = []
    report = oa.bundle(REPO, api=api, waker=lambda r: wakes.append(r) or True,
                       folder=lambda *args: pytest.fail("verified hold recovery-তে fold নয়"))
    assert report == {"folded": [], "conflict": [], "error": [], "released": [8]}
    # বাংলা (#2049): hold সরানোর সময় তার **সব নাম** সাফ হয় — ক্যানন আগে, তারপর retired
    # ভাইব্রেট। নইলে ফিল্ডে বসে থাকা পুরনো নাম পরের রানে আবার hold হয়ে ফিরে আসত।
    assert api.writes("DELETE") == [
        (f"repos/{REPO}/issues/8/labels/hold%3Aowner-review", None),
        (f"repos/{REPO}/issues/8/labels/queue%3Aneeds-owner-review", None),
    ]
    assert wakes == [REPO]
    assert not api.writes("PUT")


def test_bundle_recovery_unknown_evidence_never_folds_releases_or_wakes():
    api = FakeApi([_pr(5, [oa.NEEDS_OWNER_REVIEW]), _pr(6, [oa.NEEDS_OWNER_REVIEW])])

    def unavailable(*args, **kwargs):
        raise RuntimeError("fixture unavailable")

    report = oa.bundle(REPO, api=api, checker=unavailable,
                       folder=lambda *a: pytest.fail("unknown approval fold নয়"),
                       waker=lambda *a: pytest.fail("unknown approval wake নয়"))
    assert report == {"folded": [], "conflict": [], "error": [5, 6]}
    assert not api.writes("DELETE") and not api.writes("PATCH")


def test_bundle_recovery_is_bounded_without_folding_unchecked_prs():
    api = FakeApi([_pr(n, [oa.NEEDS_OWNER_REVIEW]) for n in range(1, 10)])
    checked = []
    report = oa.bundle(REPO, api=api, checker=lambda r, n, **kw: checked.append(n) or {"held": False},
                       waker=lambda *a: True, folder=lambda *a: pytest.fail("unchecked fold নয়"))
    assert checked == list(range(1, oa.MAX_FOLDS + 2))
    assert report["released"] == checked and not report["folded"]


def test_head_change_during_approval_lookup_preserves_the_hold(monkeypatch):
    pr = _pr(8, [oa.NEEDS_OWNER_REVIEW])
    api = _precheck_api(monkeypatch, pr, ["render.yaml: deploy"], approver="itnjel")

    def race(*args, **kwargs):
        pr["head"]["sha"] = "f" * 40
        return "itnjel"

    monkeypatch.setattr(oa.guard, "owner_approval", race)
    with pytest.raises(RuntimeError, match="approval_candidate_changed"):
        oa.precheck(REPO, 8, api=api)
    assert not api.writes("DELETE")


def test_same_pr_smart_scoped_approval_survives_main_merge_and_non_sensitive_edits():
    old_commit = "a" * 40
    head_sha = "b" * 40
    base_sha = "c" * 40
    sensitive_patch = "@@ -1 +1 @@\n-old\n+new\n"
    pr = {"number": 42, "user": {"login": "agent"}, "head": {"sha": head_sha}, "base": {"sha": base_sha}}
    head_files = [
        {"filename": ".github/workflows/pr-queue-controller.yml", "status": "modified", "sha": "2" * 40, "patch": sensitive_patch},
        {"filename": "tests/ci/test_dummy.py", "status": "modified", "sha": "3" * 40, "patch": "@@ -1 +1 @@\n+pass\n"},
    ]
    old_files = [
        {"filename": ".github/workflows/pr-queue-controller.yml", "status": "modified", "sha": "1" * 40, "patch": sensitive_patch},
    ]

    def fake_api(path, *args, **kwargs):
        if path == f"repos/{REPO}/pulls/42/reviews?per_page=100&page=1":
            return [{"id": 99, "user": {"login": "saifulhaqueniloy"}, "state": "DISMISSED", "commit_id": old_commit}]
        if path == f"repos/{REPO}/issues/42/timeline?per_page=100&page=1":
            return [{"event": "review_dismissed", "dismissed_review": {"review_id": 99, "state": "approved", "dismissal_commit_id": head_sha, "dismissal_message": ""}}]
        if path == f"repos/{REPO}/pulls/42/commits?per_page=100":
            return [{"sha": old_commit}, {"sha": head_sha}]
        if path == f"repos/{REPO}/compare/{base_sha}...{old_commit}":
            return {"files": old_files}
        return []

    approver = oa.guard.owner_approval(
        pr, head_files, repo=REPO, head_sha=head_sha, base_sha=base_sha,
        api=fake_api, approvers=({"saifulhaqueniloy"}, set()),
    )
    assert approver == "saifulhaqueniloy via Supremeai-bd/supremeai#42"


def test_only_the_newest_hold_comment_decides_the_held_head():
    head = _pr(5)["head"]["sha"]
    older = {"body": oa.hold_comment(["x"], set(), head_sha=head)}
    newer = {"body": oa.hold_comment(["x"], set(), head_sha="e" * 40)}
    assert not oa.held_for_head(REPO, 5, head, FakeApi([], comments=[older, newer]))
    assert oa.held_for_head(REPO, 5, head, FakeApi([], comments=[newer, older, {"body": "unrelated"}]))


def test_same_pr_rebase_preserves_approval_when_sensitive_file_unchanged():
    """Rebase/force-push moves commit_id out of ancestors; same-PR approval must hold
    as long as the sensitive file's exact delta is unchanged."""
    old_commit = "1" * 40
    new_head = "2" * 40
    base = "3" * 40
    sensitive_file = {
        "filename": "ops/ci/owner_approval.py",
        "status": "modified",
        "sha": "4" * 40,
        "patch": "@@ -1 +1 @@\n-old\n+new",
    }
    non_sensitive_fix = {
        "filename": "tests/test_sample.py",
        "status": "modified",
        "sha": "5" * 40,
        "patch": "@@ -1 +1 @@\n-a\n+b",
    }
    pr = {"number": 42, "user": {"login": "bot-agent"}}

    def api(path):
        if "/pulls/42/reviews?" in path:
            return [{"user": {"login": "owner"}, "state": "APPROVED", "commit_id": old_commit}]
        if path.endswith("/pulls/42/commits?per_page=100"):
            return [{"sha": new_head}]  # old_commit is NOT in ancestors (rebased)
        if path == f"repos/{REPO}/compare/{base}...{old_commit}":
            return {"files": [sensitive_file]}
        raise AssertionError(path)

    from ops.ci import tiny_brain_pr_guard as guard

    approver = guard.owner_approval(
        pr, [sensitive_file, non_sensitive_fix],
        repo=REPO, head_sha=new_head, base_sha=base, api=api,
        approvers=({"owner"}, set()),
    )
    assert approver is not None and "owner" in approver


def test_nonsensitive_pr_preserves_approval_after_followup_fixes():
    """PR with no sensitive files (e.g. approved for code budget / AI hold) keeps
    owner approval across follow-up non-sensitive fix pushes."""
    old_commit = "a" * 40
    new_head = "b" * 40
    base = "c" * 40
    old_file = {"filename": "tests/test_a.py", "status": "modified", "sha": "d" * 40, "patch": "+x"}
    new_file = {"filename": "tests/test_a.py", "status": "modified", "sha": "e" * 40, "patch": "+x\n+y"}
    pr = {"number": 43, "user": {"login": "bot-agent"}}

    def api(path):
        if "/pulls/43/reviews?" in path:
            return [{"user": {"login": "owner"}, "state": "APPROVED", "commit_id": old_commit}]
        if path == f"repos/{REPO}/compare/{base}...{old_commit}":
            return {"files": [old_file]}
        raise AssertionError(path)

    from ops.ci import tiny_brain_pr_guard as guard

    approver = guard.owner_approval(
        pr, [new_file],
        repo=REPO, head_sha=new_head, base_sha=base, api=api,
        approvers=({"owner"}, set()),
    )
    assert approver == "owner"


def test_precheck_treats_ai_low_value_hold_as_admin_approval_hold(monkeypatch):
    # বাংলা (fix(ci) #3166, future-work #4): AI low-value hold → precheck held (ভারী lane বন্ধ —
    # failed-CI নয়, Admin-Approval Hold); নতুন hold-লেবেল/মন্তব্য লেখা হয় না।
    pr = _pr(5, ["hold:needs-fix", "ai:low-value"])
    api = _precheck_api(monkeypatch, pr, [])
    result = oa.precheck(REPO, 5, api=api)
    assert result["held"] is True and result["reason"] == "ai_low_value_hold"
    assert "AI low-value hold" in result["reasons"][0]
    assert not api.writes("POST") and not api.writes("DELETE")


def test_precheck_releases_ai_hold_when_owner_already_approved(monkeypatch):
    # বাংলা (fix(ci) #3166, future-work #3): verified owner Approve থাকলে precheck-ই AI hold ছাড়ে।
    pr = _pr(5, ["hold:needs-fix", "ai:low-value"])
    api = _precheck_api(monkeypatch, pr, [], approver="SaifulHaqueNiloy")
    result = oa.precheck(REPO, 5, api=api)
    assert result["held"] is False
    deleted = {path for path, _ in api.writes("DELETE")}
    assert {f"repos/{REPO}/issues/5/labels/ai%3Alow-value",
            f"repos/{REPO}/issues/5/labels/hold%3Aneeds-fix"} <= deleted
