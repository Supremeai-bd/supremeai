"""promote_next_pr: পরের eligible PR জাগানোর চুক্তি-টেস্ট (fix(ci) #3166, future-work #5)।

বাংলা: eligibility-ফিল্টার (draft/hold:owner-review/CONFLICTING/লাল-চেক) gh-এর --jq-তে
server-side মূল্যায়িত — অফলাইন টেস্ট তাই জাগানোর মেকানিক্স কভার করে: update-branch
প্রথম পছন্দ, refused হলে bounded rerun (attempt/runs ≥ 2 হলে নয় — অন্ধ লুপ নয়)।
"""

from __future__ import annotations

import json
import subprocess

from ops.ci import promote_next_pr as pnp

REPO = "Supremeai-bd/supremeai"
NEXT = [{"number": 3156, "isDraft": False, "headRefName": "chore/x", "headRefOid": "b" * 40,
         "labels": [], "mergeable": "MERGEABLE", "statusCheckRollup": []}]


def _cp(stdout: str = "", rc: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(["gh"], rc, stdout, "")


def test_no_eligible_pr_is_a_clean_noop():
    assert pnp.wake_next_pr(REPO, gh=lambda cmd: _cp("[]")) == {"woke": None, "reason": "no_eligible_pr"}


def test_update_branch_wakes_the_lowest_eligible_pr():
    seen: list[list[str]] = []

    def gh(cmd):
        seen.append(cmd)
        if cmd[:2] == ["pr", "list"]:
            return _cp(json.dumps(NEXT))
        return _cp("{}", 0)  # বাংলা: update-branch সফল

    assert pnp.wake_next_pr(REPO, exclude=3155, gh=gh) == {
        "woke": 3156, "branch": "chore/x", "action": "update_branch"}
    assert any("pulls/3156/update-branch" in " ".join(c) for c in seen)


def test_update_refused_falls_back_to_bounded_rerun():
    reruns: list[list[str]] = []

    def gh(cmd):
        s = " ".join(cmd)
        if cmd[:2] == ["pr", "list"]:
            return _cp(json.dumps(NEXT))
        if "update-branch" in s:
            return _cp("", 1)  # বাংলা: base-এ নতুন কমিট নেই
        if cmd[:2] == ["run", "list"]:
            return _cp(json.dumps([{"databaseId": 77, "headSha": "b" * 40}]))
        if s.endswith("actions/runs/77"):
            return _cp(json.dumps({"run_attempt": 1}))
        if "ci-pr.yml/runs" in s:
            return _cp(json.dumps({"total_count": 1}))
        if cmd[:2] == ["run", "rerun"]:
            reruns.append(cmd)
            return _cp("", 0)
        return _cp("{}", 0)

    assert pnp.wake_next_pr(REPO, exclude=3155, gh=gh) == {
        "woke": 3156, "branch": "chore/x", "action": "rerun_ci"}
    assert reruns and "77" in " ".join(reruns[0])


def test_max_auto_rechecks_is_never_exceeded():
    # বাংলা: attempt ≥ 2 বা run ≥ 2 → আর rerun নয় (অন্ধ auto-recheck লুপ নিষিদ্ধ)।
    def gh(cmd):
        s = " ".join(cmd)
        if cmd[:2] == ["pr", "list"]:
            return _cp(json.dumps(NEXT))
        if "update-branch" in s:
            return _cp("", 1)
        if cmd[:2] == ["run", "list"]:
            return _cp(json.dumps([{"databaseId": 77, "headSha": "b" * 40}]))
        if s.endswith("actions/runs/77"):
            return _cp(json.dumps({"run_attempt": 2}))
        if "ci-pr.yml/runs" in s:
            return _cp(json.dumps({"total_count": 2}))
        if cmd[:2] == ["run", "rerun"]:
            raise AssertionError("bounded recheck সীমার বাইরে rerun নিষিদ্ধ")
        return _cp("{}", 0)

    out = pnp.wake_next_pr(REPO, exclude=3155, gh=gh)
    assert out == {"woke": None, "reason": "max_auto_rechecks", "pr": 3156}


def test_rank2_skipped_pr_gets_extra_bounded_wake_when_promoted():
    # বাংলা: PR #3195 রিগ্রেশন — Rank-2 অবস্থায় PR Checks skipped থাকলে attempt=2-এও Rank-1 হয়ে জাগতে পারবে।
    pr_rank2_skipped = [{
        **NEXT[0],
        "number": 3195,
        "statusCheckRollup": [{"name": "PR Checks (Tier 1: syntax + guards + fast suite + readiness)", "conclusion": "SKIPPED"}],
    }]
    reruns: list[list[str]] = []

    def gh(cmd):
        s = " ".join(cmd)
        if cmd[:2] == ["pr", "list"]:
            return _cp(json.dumps(pr_rank2_skipped))
        if "update-branch" in s:
            return _cp("", 1)
        if cmd[:2] == ["run", "list"]:
            return _cp(json.dumps([{"databaseId": 99, "headSha": "b" * 40}]))
        if s.endswith("actions/runs/99"):
            return _cp(json.dumps({"run_attempt": 2}))
        if "ci-pr.yml/runs" in s:
            return _cp(json.dumps({"total_count": 1}))
        if cmd[:2] == ["run", "rerun"]:
            reruns.append(cmd)
            return _cp("", 0)
        return _cp("{}", 0)

    assert pnp.wake_next_pr(REPO, exclude=3194, gh=gh) == {
        "woke": 3195, "branch": "chore/x", "action": "rerun_ci"}
    assert reruns and "99" in " ".join(reruns[0])


def test_in_progress_pr_is_not_interrupted_by_update_branch():
    # বাংলা: PR #3207 রিগ্রেশন — চেক IN_PROGRESS থাকলে update-branch চালিয়ে CI cancel করা যাবে না।
    pr_running = [{
        **NEXT[0],
        "number": 3207,
        "statusCheckRollup": [{"name": "core-pr-ci/all-gates", "status": "IN_PROGRESS", "conclusion": ""}],
    }]

    def gh(cmd):
        if cmd[:2] == ["pr", "list"]:
            return _cp(json.dumps(pr_running))
        raise AssertionError(f"should not call update-branch/rerun while in progress: {cmd}")

    assert pnp.wake_next_pr(REPO, exclude=3206, gh=gh) == {
        "woke": None, "reason": "already_in_progress", "pr": 3207}
    # Commit-status (StatusContext) uses `state: "PENDING"` instead of `status`
    pr_pending_status = [{
        **NEXT[0],
        "number": 3230,
        "statusCheckRollup": [{"context": "core-pr-ci/all-gates", "state": "PENDING"}],
    }]
    assert pnp.wake_next_pr(REPO, exclude=3226, gh=lambda cmd: _cp(json.dumps(pr_pending_status))) == {
        "woke": None, "reason": "already_in_progress", "pr": 3230}


def test_already_green_pr_merges_directly_without_redundant_update_branch():
    # বাংলা: PR #3237 রিগ্রেশন — core-pr-ci/all-gates ইতিমধ্যে SUCCESS হলে সরাসরি squash merge, update-branch নয়।
    pr_green = [{
        **NEXT[0],
        "number": 3237,
        "statusCheckRollup": [{"context": "core-pr-ci/all-gates", "state": "SUCCESS"}],
    }]
    seen: list[list[str]] = []

    def gh(cmd):
        seen.append(cmd)
        if cmd[:2] == ["pr", "list"]:
            return _cp(json.dumps(pr_green))
        if cmd[:2] == ["pr", "merge"]:
            return _cp("", 0)
        raise AssertionError(f"should not call update-branch/rerun when already green: {cmd}")

    assert pnp.wake_next_pr(REPO, exclude=3234, gh=gh) == {
        "woke": 3237, "branch": "chore/x", "action": "direct_merge"}
    assert any(c[:3] == ["pr", "merge", "3237"] for c in seen)


def test_main_stays_zero_and_prints_a_json_report(capsys):
    # বাংলা: জাগানো advisory — কোনো ব্যর্থতায় exit-লাল নয়।
    def gh(cmd):
        if cmd[:2] == ["pr", "list"]:
            return _cp(json.dumps(NEXT))
        return _cp("{}", 0)

    assert pnp.main(["--repo", REPO], gh=gh) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["woke"] == 3156
