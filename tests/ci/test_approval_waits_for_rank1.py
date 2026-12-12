"""Passed PR waiting for admin approval or rank is never re-run until Rank 1 (owner rule 2026-12-10).

বাংলা: wake_landing-এর অপেক্ষা-নীতি আর owner-approved landing-only rerun। FakeApi/fixture
test_owner_approval.py থেকে (একই offline API চুক্তি)।
"""

from __future__ import annotations

import pytest

from scripts.ci import owner_approval as oa
from test_owner_approval import REPO, VERIFIED, FakeApi


def _wake(api, **kwargs):
    from scripts.ci import queue_landing_hold as qlh

    return qlh.wake_landing(REPO, "5" * 40, api=api, **kwargs)


def test_labeled_wake_waits_only_for_trailing_jobs_then_reruns_only_landing():
    """বাংলা (#2050): hold-এর ৪০s পরে Approve — warning-summary তখনো চলছিল, job rerun প্রত্যাখ্যাত হতো।
    landing শেষ কিন্তু run চলমান → সীমিত অপেক্ষা, তারপর শুধু landing job।"""
    sleeps: list[float] = []
    api = FakeApi([], runs={"statuses": ["in_progress", "in_progress", "completed"],
                            "jobs": [VERIFIED, {"id": 77, "name": oa.LANDING_JOB, "status": "completed",
                                                "conclusion": "success"}]})
    assert _wake(api, wait_s=150, sleep=sleeps.append) == "rerun_landing"
    assert len(sleeps) == 2 and api.writes("POST") == [(f"repos/{REPO}/actions/jobs/77/rerun", None)]


def test_labeled_wake_never_waits_on_real_running_ci():
    """বাংলা: landing এখনো চলেনি = আসল CI চলছে; সেই run নিজেই land করবে — lock আটকে অপেক্ষা নয়।"""
    sleeps: list[float] = []
    api = FakeApi([], runs={"statuses": ["in_progress", "completed"],
                            "jobs": [dict(VERIFIED, status="in_progress", conclusion=None),
                                     {"id": 77, "name": oa.LANDING_JOB, "status": "queued", "conclusion": None}]})
    assert _wake(api, wait_s=150, sleep=sleeps.append) == "running"
    assert sleeps == [] and not api.writes("POST")


def test_wake_gives_up_after_the_bounded_wait():
    clock = iter(range(0, 1000, 60))
    api = FakeApi([], runs={"statuses": ["in_progress"] * 50,
                            "jobs": [VERIFIED, {"id": 77, "name": oa.LANDING_JOB, "status": "completed",
                                                "conclusion": "success"}]})
    assert _wake(api, wait_s=150, sleep=lambda _: None, clock=lambda: next(clock)) == "running"
    assert not api.writes("POST")


def test_wake_never_blind_reruns_a_red_verification():
    api = FakeApi([], runs={"jobs": [dict(VERIFIED, conclusion="failure"),
                                     {"id": 77, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "skipped"}]})
    assert _wake(api) == "ci_not_green"
    assert not api.writes("POST")


def test_wake_reruns_the_whole_run_only_when_full_ci_never_ran():
    api = FakeApi([], runs={"jobs": [dict(VERIFIED, conclusion="skipped"),
                                     {"id": 77, "name": oa.LANDING_JOB, "status": "completed", "conclusion": "skipped"}]})
    assert _wake(api) == "rerun_full"
    assert api.writes("POST") == [(f"repos/{REPO}/actions/runs/7/rerun", None)]


def _check(name, conclusion, url=""):
    return {"name": name, "status": "COMPLETED", "conclusion": conclusion, "detailsUrl": url}


OWNER_HELD_CHECKS = [
    _check("PR Verification", "SUCCESS"),
    _check("PR Landing Decision", "SUCCESS", "https://github.com/o/r/actions/runs/41/job/42"),
    _check("Owner Review Hold (out of queue)", "SUCCESS"),
    _check("Merge Verified PR", "SKIPPED"),
]


def test_rank1_waker_reruns_only_the_landing_of_an_owner_approved_green_pr(monkeypatch):
    """বাংলা: approve-এর পর PR Rank 1-এ উঠলে — full CI নয়, gate নয়, শুধু landing (approval পড়তে)।"""
    from scripts.ci import queue_landing_hold as qlh

    assert qlh.owner_released_landing(OWNER_HELD_CHECKS) == ("41", "42")
    calls = []
    monkeypatch.setattr(qlh.subprocess, "check_call", lambda argv, **kw: calls.append(argv))
    assert qlh.rerun_held_landing("supremeai", 5, OWNER_HELD_CHECKS, dry=False) is True
    assert calls == [["gh", "run", "rerun", "--job", "42", "--repo", "Supremeai-bd/supremeai"]]


@pytest.mark.parametrize("index,conclusion", [
    (0, "FAILURE"), (0, "SKIPPED"), (1, "FAILURE"), (2, "SKIPPED"), (3, "SUCCESS"), (3, "FAILURE"),
])
def test_owner_released_landing_needs_green_ci_and_a_real_owner_hold(index, conclusion):
    from scripts.ci import queue_landing_hold as qlh

    checks = [dict(c) for c in OWNER_HELD_CHECKS]
    checks[index]["conclusion"] = conclusion
    assert qlh.owner_released_landing(checks) is None
    assert qlh.owner_released_landing([dict(c, detailsUrl="") for c in OWNER_HELD_CHECKS]) is None


def test_landing_rerun_argv_is_valid_gh_syntax(monkeypatch):
    """বাংলা (২০২৬-১২-১০): `gh run rerun <run> --job <id>` gh প্রত্যাখ্যান করে ("specify only one of
    <run-id> or --job") — আগে প্রতিটি landing-only wake নীরবে ব্যর্থ হয়ে full rerun-এ পড়ত।"""
    from scripts.ci import queue_landing_hold as qlh

    calls = []
    monkeypatch.setattr(qlh.subprocess, "check_call", lambda argv, **kw: calls.append(argv))
    qlh.rerun_held_landing("supremeai", 5, OWNER_HELD_CHECKS, dry=False)
    (argv,) = calls
    positional = [a for i, a in enumerate(argv[3:], 3) if not a.startswith("-") and not argv[i - 1].startswith("-")]
    assert argv[:3] == ["gh", "run", "rerun"] and positional == [] and argv[argv.index("--job") + 1] == "42"


class ApprovalApi(FakeApi):
    def __init__(self, prs, check_runs=None):
        super().__init__(prs)
        self.check_runs = check_runs

    def __call__(self, *args, payload=None, check=True):
        if args and "/check-runs" in str(args[0]):
            self.calls.append((args, payload))
            return {"check_runs": self.check_runs} if self.check_runs is not None else None
        return super().__call__(*args, payload=payload, check=check)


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


GREEN_BUT_HOLD_FAILED = [
    {"name": "PR Verification", "conclusion": "success"},
    {"name": oa.LANDING_JOB, "conclusion": "success"},
    {"name": oa.OWNER_HOLD_JOB, "conclusion": "failure"},
    {"name": "Merge Verified PR", "conclusion": "skipped"},
]


def test_approval_releases_a_pr_whose_only_red_was_the_hold_publication():
    """বাংলা (#2057): hold job নিজেই ব্যর্থ → sync `hold:ci-failed`; owner-এর Approve সেটাও ছাড়ায়।"""
    woke = []
    api = ApprovalApi([_pr(5, [oa.CI_FAILED])], GREEN_BUT_HOLD_FAILED)
    result = oa.approved(REPO, 5, "paykaribazaronline", api=api, waker=lambda r: woke.append(r) or True)
    assert result == {"released": True, "action": "wake_rank1", "reason": "hold_publication_failed"}
    # বাংলা (#2049): hold সরালে তার **সব** নাম সাফ হয় — ক্যানন `hold:ci-failed` আগে,
    # তারপর retired `queue:ci-failed`। দুটো আলাদা লেবেল হিসেবে বেঁচে থাকলে ফিল্ডের
    # পুরনোটা পরের রানে আবার hold হয়ে ফিরে আসত।
    assert api.writes("DELETE") == [
        (f"repos/{REPO}/issues/5/labels/hold%3Aci-failed", None),
        (f"repos/{REPO}/issues/5/labels/queue%3Aci-failed", None),
    ] and woke == [REPO]


@pytest.mark.parametrize("check_runs", [
    None, [],
    GREEN_BUT_HOLD_FAILED + [{"name": "Tier 1: Fast Safety Gate", "conclusion": "failure"}],
    [dict(r, conclusion="failure") if r["name"] == oa.LANDING_JOB else r for r in GREEN_BUT_HOLD_FAILED],
    [r for r in GREEN_BUT_HOLD_FAILED if r["name"] != oa.LANDING_JOB],
    [dict(r, conclusion="success") if r["name"] == oa.OWNER_HOLD_JOB else r for r in GREEN_BUT_HOLD_FAILED],
])
def test_approval_never_clears_a_real_ci_failure(check_runs):
    unlabeled = ApprovalApi([_pr(6, [])], GREEN_BUT_HOLD_FAILED)
    assert oa.approved(REPO, 6, "paykaribazaronline", api=unlabeled, waker=lambda r: True)["released"] is False
    api = ApprovalApi([_pr(5, [oa.CI_FAILED])], check_runs)
    assert oa.approved(REPO, 5, "paykaribazaronline", api=api, waker=lambda r: True) == {
        "released": False, "reason": "no_owner_hold"}
    assert not api.writes("DELETE")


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


def test_owner_hold_step_retries_once_with_the_workflow_token_without_bundling():
    import yaml
    from pathlib import Path

    wf = yaml.safe_load((Path(__file__).resolve().parents[2] / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))
    step = wf["jobs"]["owner-review-hold"]["steps"][-1]
    assert step["env"]["FALLBACK_GH_TOKEN"] == "${{ github.token }}"
    first, retry = [line.strip() for line in step["run"].splitlines() if "owner_approval.py hold" in line]
    assert first.startswith("if ! python3") and "--no-bundle" not in first
    assert retry.startswith('GH_TOKEN="$FALLBACK_GH_TOKEN" python3') and retry.endswith("--no-bundle")


def test_owner_hold_fallback_token_can_label_a_pull_request():
    """বাংলা (#2142): fallback `github.token`-এ শুধু `issues: write` ছিল → PR label POST 403, hold ব্যর্থ, hold:ci-failed।"""
    import yaml
    from pathlib import Path

    wf = yaml.safe_load((Path(__file__).resolve().parents[2] / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))
    perms = wf["jobs"]["owner-review-hold"]["permissions"]
    assert perms["pull-requests"] == "write" and perms["issues"] == "write"
