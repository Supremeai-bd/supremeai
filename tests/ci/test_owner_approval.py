"""Owner-approval lane (#1420): out-of-queue hold, single bundle, release on owner Approve."""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import owner_approval as oa

REPO = "Supremeai-bd/supremeai"
MAIN = "m" * 40


def _pr(number, labels=(), *, author="paykaribazaronline", base=MAIN, draft=False, state="open"):
    return {"number": number, "state": state, "draft": draft, "user": {"login": author},
            "labels": [{"name": n} for n in labels], "mergeable_state": "clean",
            "head": {"sha": f"{number:040d}", "ref": f"branch-{number}", "repo": {"full_name": REPO}},
            "base": {"sha": base, "ref": "main"}}


class FakeApi:
    def __init__(self, prs, runs=None):
        self.prs = {p["number"]: p for p in prs}
        self.runs = runs or {}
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
            return []
        if endpoint == f"repos/{REPO}/git/ref/heads/main":
            return {"object": {"sha": MAIN}}
        if "/actions/workflows/" in endpoint:
            return {"workflow_runs": [{"id": 7}]} if self.runs else {"workflow_runs": []}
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
    assert (f"repos/{REPO}/issues/5/labels/queue:rank-1", None) in api.writes("DELETE")
    body = next(p["body"] for path, p in api.writes("POST") if path.endswith("/comments"))
    assert "render.yaml: deploy" in body and "@SaifulHaqueNiloy".lower() in body.lower()
    assert "@paykaribazaronline" not in body


def test_several_admin_prs_fold_into_the_oldest_one():
    prs = [_pr(9, [oa.NEEDS_OWNER_REVIEW]), _pr(4, [oa.NEEDS_OWNER_REVIEW]), _pr(6, [oa.NEEDS_OWNER_REVIEW])]
    folded = []
    api = FakeApi(prs)
    report = oa.bundle(REPO, api=api, folder=lambda repo, ref, n, tok: folded.append((ref, n)) or "merged")
    assert folded == [("branch-4", 6), ("branch-4", 9)]
    assert report["folded"] == [6, 9]
    closed = [path for path, p in api.writes("PATCH") if p == {"state": "closed"}]
    assert closed == [f"repos/{REPO}/pulls/6", f"repos/{REPO}/pulls/9"]


def test_bundle_skips_needs_fix_drafts_and_single_prs():
    prs = [_pr(4, [oa.NEEDS_OWNER_REVIEW]), _pr(6, [oa.NEEDS_OWNER_REVIEW, "queue:needs-fix"]),
           _pr(8, [oa.NEEDS_OWNER_REVIEW], draft=True)]
    report = oa.bundle(REPO, api=FakeApi(prs), folder=lambda *a: (_ for _ in ()).throw(AssertionError("no fold")))
    assert report == {"folded": [], "conflict": [], "error": []}


def test_fold_conflict_keeps_the_pr_open_for_its_own_approval():
    api = FakeApi([_pr(4, [oa.NEEDS_OWNER_REVIEW]), _pr(6, [oa.NEEDS_OWNER_REVIEW])])
    report = oa.bundle(REPO, api=api, folder=lambda *a: "conflict")
    assert report["conflict"] == [6]
    assert not [p for _, p in api.writes("PATCH") if p == {"state": "closed"}]


def test_owner_approval_releases_hold_and_reruns_landing():
    api = FakeApi([_pr(5, [oa.NEEDS_OWNER_REVIEW])],
                  runs={"jobs": [{"id": 77, "name": oa.LANDING_JOB, "status": "completed"}]})
    assert oa.approved(REPO, 5, "ziaulhaquezia01", api=api) == {"released": True, "action": "rerun_landing"}
    assert (f"repos/{REPO}/issues/5/labels/{oa.NEEDS_OWNER_REVIEW}", None) in api.writes("DELETE")
    assert (f"repos/{REPO}/actions/jobs/77/rerun", None) in api.writes("POST")


def test_owner_approval_on_a_stale_base_updates_the_branch():
    api = FakeApi([_pr(5, [oa.NEEDS_OWNER_REVIEW], base="o" * 40)])
    assert oa.approved(REPO, 5, "SaifulHaqueNiloy", api=api)["action"] == "update_branch"
    assert any(path.endswith("/update-branch") for path, _ in api.writes("PUT"))


def test_agent_author_or_unknown_reviewers_never_release():
    for reviewer, author in (("paykaribazaronline", "someone"), ("random-user", "paykaribazaronline"),
                             ("itnjel", "itnjel")):
        api = FakeApi([_pr(5, [oa.NEEDS_OWNER_REVIEW], author=author)])
        assert oa.approved(REPO, 5, reviewer, api=api)["released"] is False
        assert not api.writes("DELETE")


def test_approval_workflow_runs_main_script_only_for_held_prs():
    wf = yaml.safe_load((ROOT / ".github/workflows/owner-approval.yml").read_text(encoding="utf-8"))
    assert list(wf[True]) == ["pull_request_review"]
    job = wf["jobs"]["release-owner-hold"]
    assert "github.event.review.state == 'approved'" in job["if"]
    assert "queue:needs-owner-review" in job["if"]
    assert "environment" not in job
    assert job["steps"][0]["with"]["ref"] == "main"
    assert not any("gh pr merge" in step.get("run", "") for step in job["steps"])
