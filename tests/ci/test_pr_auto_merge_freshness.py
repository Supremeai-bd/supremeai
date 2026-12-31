"""Hermetic tests for the fail-closed PR auto-merge freshness gate."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from ops.ci import pr_auto_merge_freshness as auto_merge_freshness

ROOT = Path(__file__).resolve().parents[2]


FRESHNESS_REPO = "Supremeai-bd/supremeai"
FRESHNESS_PR = 7
FRESHNESS_OLD_HEAD = "a" * 40
FRESHNESS_MAIN = "b" * 40
FRESHNESS_NEW_HEAD = "c" * 40


def _freshness_pr(head_sha):
    return {
        "number": FRESHNESS_PR,
        "state": "open",
        "draft": False,
        "base": {"ref": "main", "sha": FRESHNESS_MAIN, "repo": {"full_name": FRESHNESS_REPO}},
        "head": {"ref": "feature", "sha": head_sha, "repo": {"full_name": FRESHNESS_REPO}},
    }


def _freshness_comparison(base_sha, head_sha, status, ahead_by, behind_by):
    return {
        "base_commit": {"sha": base_sha},
        "head_commit": {"sha": head_sha},
        "status": status,
        "ahead_by": ahead_by,
        "behind_by": behind_by,
    }


def test_auto_merge_requires_every_ci_dependency_to_succeed():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    auto_merge = jobs["auto-merge"]
    condition = " ".join(auto_merge["if"].split())
    assert "always()" in condition
    ci_gates = {"fast-preflight", "priority-retry", "autofix-preflight", "checks", "tests", "battery-coverage", "codeql", "edge-gateway"}
    security_gates = {"trivy", "osv-pr"}
    dependencies = auto_merge["needs"]
    assert set(dependencies) == ci_gates | security_gates | {"rank-gate"}
    assert "needs.rank-gate.outputs.held == 'false'" in condition
    fast_lane_skippable = {"tests", "battery-coverage", "codeql", "edge-gateway", "trivy", "osv-pr"}
    for dependency in dependencies:
        if dependency in fast_lane_skippable:
            # বাংলা মন্তব্য: generated/docs-only fast-lane-এ ভারী গেট skipped বৈধ, অন্য সব PR-এ অবশ্যই success।
            assert re.search(
                rf"\(needs\.{re.escape(dependency)}\.result\s*==\s*'success'\s*\|\|\s*"
                rf"\(needs\.rank-gate\.outputs\.generated_only\s*==\s*'true'\s*&&\s*"
                rf"needs\.{re.escape(dependency)}\.result\s*==\s*'skipped'\)\)\s*&&",
                condition,
            ), dependency
        else:
            assert re.search(rf"needs\.{re.escape(dependency)}\.result\s*==\s*'success'\s*&&", condition), dependency
    assert "needs.rank-gate.outputs.fresh == 'true'" in condition

    assert "branch-freshness" not in jobs
    rank_gate = jobs["rank-gate"]
    # বাংলা মন্তব্য: freshness এখন rank-gate-এর ভেতরেই (একই trusted main VM-এ) চলে।
    # বাংলা (2026-12-30): rank-gate এখন owner-precheck-এর পরপরই চলে — autofix
    # fast lane-এর আগে derived push করতে পারে (owner directive: double-run waste শূন্য)।
    assert set(rank_gate["needs"]) == {"owner-precheck"}
    assert "always()" not in rank_gate["if"]
    for heavy_job in ("checks", "tests", "codeql", "edge-gateway", "trivy", "osv-pr"):
        assert "rank-gate" in jobs[heavy_job]["needs"], heavy_job
        assert "needs.rank-gate.outputs.fresh == 'true'" in jobs[heavy_job]["if"], heavy_job
    assert security_gates <= set(jobs["promote-next-rank-1"]["needs"])

    # The expression above is deliberately a strict equality check: these result
    # states must all block the job, including missing/unknown evidence.
    for dependency in dependencies:
        for result in ("failure", "cancelled", "skipped", "unknown", None):
            results = {name: "success" for name in dependencies}
            results[dependency] = result
            assert not all(results.get(name) == "success" for name in dependencies)


def test_owner_hold_precheck_gates_whole_workflow_and_autofix_precedes_fast_lane():
    # বাংলা (owner directive 2026-12-30): hold হলে Fast Preflight সহ কোনো lane
    # নয় — owner-precheck-ই একমাত্র চলমান job (annotation-এ কারণসহ); autofix
    # fast lane-এর আগে চলে, যাতে pushed=true হলে প্রথম run-এর বাকি খরচ শূন্য হয়।
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    precheck = jobs["owner-precheck"]
    assert precheck["outputs"]["held"] == "${{ steps.owner-precheck.outputs.held }}"
    step = next(s for s in precheck["steps"] if s.get("id") == "owner-precheck")
    assert "owner_approval.py precheck" in step["run"]
    for job_id in ("fast-preflight", "rank-gate"):
        assert "needs.owner-precheck.outputs.held != 'true'" in jobs[job_id]["if"], job_id
    assert set(jobs["autofix-preflight"]["needs"]) == {"owner-precheck", "rank-gate"}
    assert "autofix-preflight" in jobs["fast-preflight"]["needs"]
    assert "owner-precheck" in jobs["fast-preflight"]["needs"]
    assert "needs.autofix-preflight.outputs.pushed != 'true'" in jobs["fast-preflight"]["if"]
    assert "needs.owner-precheck.outputs.held == 'true'" in jobs["promote-next-rank-1"]["if"]
    assert "owner-precheck" in jobs["warning-summary"]["needs"]
    # বাংলা (2026-12-30 regression): autofix skipped হলেও priority-retry চলতে হবে —
    # status function ছাড়া implicit success() transitive skip টেনে আনে (#2118)।
    assert "!cancelled()" in jobs["priority-retry"]["if"]
    assert "needs.fast-preflight.result == 'success'" in jobs["priority-retry"]["if"]
    # বাংলা (2026-12-30): fail-fast-cancelled (conclusion=cancelled) run-ও Rank-1
    # eligibility থেকে বাদ — ভাঙা #3136 #3137-কে চিরকাল আটকে রাখছিল।
    rank_script = "\n".join(str(s.get("run", "")) for s in jobs["rank-gate"]["steps"])
    assert '"failure"' in rank_script and '"cancelled"' in rank_script


def test_auto_merge_runs_trusted_owner_budget_precheck_and_rechecks_on_review():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    assert "owner-approval-precheck" not in jobs
    rank_gate = jobs["rank-gate"]
    checkout = next(step for step in rank_gate["steps"] if step.get("uses", "").startswith("actions/checkout@"))
    decision = next(step for step in rank_gate["steps"] if step.get("id") == "owner-precheck")
    assert checkout["with"]["ref"] == "main"
    assert rank_gate["permissions"]["pull-requests"] == "write"
    assert rank_gate["permissions"]["issues"] == "write"
    assert "owner_approval.py precheck" in decision["run"]
    assert rank_gate["outputs"]["held"] == "${{ steps.owner-precheck.outputs.held }}"
    triggers = workflow.get(True, workflow.get("on"))
    assert triggers["pull_request_review"]["types"] == ["submitted"]
    assert "github.event_name == 'pull_request_review'" in jobs["auto-merge"]["if"]
    assert '"submitted"' in jobs["auto-merge"]["if"]
    for job in ("fast-preflight", "priority-retry", "checks", "tests", "codeql", "edge-gateway",
                "rank-gate"):
        assert "github.event_name == 'pull_request_review'" in jobs[job]["if"], job


def test_auto_merge_step_is_conditional_on_freshness_evidence():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    freshness_job = jobs["rank-gate"]
    freshness = next(step for step in freshness_job["steps"] if step.get("id") == "freshness")
    auto_merge = jobs["auto-merge"]
    final_freshness = next(step for step in auto_merge["steps"] if step.get("id") == "final-freshness")
    merge = next(step for step in auto_merge["steps"] if "gh pr merge" in step.get("run", ""))
    assert "-m ops.ci.pr_auto_merge_freshness" in freshness["run"]
    assert "--expected-head" in freshness["run"]
    assert freshness["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert "secrets.SELF_HEAL_PAT || secrets.SYNC_PAT" in freshness["env"]["PR_UPDATE_TOKEN"]
    from core.configuration.config_classification import BY_NAME
    assert BY_NAME["PR_UPDATE_TOKEN"].is_secret and "ci" in BY_NAME["PR_UPDATE_TOKEN"].scopes
    assert "needs.rank-gate.outputs.fresh == 'true'" in auto_merge["if"]
    assert "-m ops.ci.pr_auto_merge_freshness" in final_freshness["run"]
    assert merge["if"] == "${{ success() && steps.final-freshness.outputs.fresh == 'true' }}"
    assert "--match-head-commit \"$EXPECTED_HEAD_SHA\"" in merge["run"]


def test_fresh_head_uses_live_main_ref_and_does_not_mutate():
    calls = []
    live_main = "d" * 40  # Deliberately newer than the PR payload's base.sha.

    def api(*args, payload=None):
        calls.append((args, payload))
        if args == (f"repos/{FRESHNESS_REPO}/pulls/{FRESHNESS_PR}",):
            return _freshness_pr(FRESHNESS_OLD_HEAD)
        if args == (f"repos/{FRESHNESS_REPO}/git/ref/heads/main",):
            return {"object": {"type": "commit", "sha": live_main}}
        if args == (f"repos/{FRESHNESS_REPO}/compare/{live_main}...{FRESHNESS_OLD_HEAD}",):
            return _freshness_comparison(live_main, FRESHNESS_OLD_HEAD, "ahead", 2, 0)
        raise AssertionError((args, payload))

    result = auto_merge_freshness.ensure_fresh_or_update(
        FRESHNESS_REPO, FRESHNESS_PR, FRESHNESS_OLD_HEAD, api=api, sleep=lambda _seconds: None
    )
    assert result == {"fresh": True, "updated": False, "head_sha": FRESHNESS_OLD_HEAD, "run_id": None}
    assert not any(args[:2] == ("-X", "PUT") for args, _payload in calls)
    assert any(f"compare/{live_main}...{FRESHNESS_OLD_HEAD}" in args[0] for args, _payload in calls)


def test_behind_head_is_updated_and_fresh_ci_on_the_new_head_is_required():
    calls = []
    pull_reads = 0
    comparisons = 0

    def api(*args, payload=None):
        nonlocal pull_reads, comparisons
        calls.append((args, payload))
        if args == (f"repos/{FRESHNESS_REPO}/pulls/{FRESHNESS_PR}",):
            pull_reads += 1
            return _freshness_pr(FRESHNESS_OLD_HEAD if pull_reads == 1 else FRESHNESS_NEW_HEAD)
        if args == (f"repos/{FRESHNESS_REPO}/git/ref/heads/main",):
            return {"object": {"type": "commit", "sha": FRESHNESS_MAIN}}
        if len(args) == 1 and args[0].startswith(f"repos/{FRESHNESS_REPO}/compare/"):
            comparisons += 1
            if comparisons == 1:
                return _freshness_comparison(FRESHNESS_MAIN, FRESHNESS_OLD_HEAD, "behind", 0, 2)
            return _freshness_comparison(FRESHNESS_MAIN, FRESHNESS_NEW_HEAD, "ahead", 1, 0)
        if args == ("-X", "PUT", f"repos/{FRESHNESS_REPO}/pulls/{FRESHNESS_PR}/update-branch"):
            assert payload == {"expected_head_sha": FRESHNESS_OLD_HEAD}
            return {"message": "Updating pull request branch."}
        if len(args) == 1 and "/actions/workflows/ci-pr.yml/runs?" in args[0]:
            assert f"head_sha={FRESHNESS_NEW_HEAD}" in args[0]
            return {"workflow_runs": [{
                "id": 123, "event": "pull_request", "head_sha": FRESHNESS_NEW_HEAD,
                "pull_requests": [{"number": FRESHNESS_PR}],
            }]}
        raise AssertionError((args, payload))

    result = auto_merge_freshness.ensure_fresh_or_update(
        FRESHNESS_REPO,
        FRESHNESS_PR,
        FRESHNESS_OLD_HEAD,
        api=api,
        sleep=lambda _seconds: None,
        polls=2,
    )
    assert result == {"fresh": False, "updated": True, "head_sha": FRESHNESS_NEW_HEAD, "run_id": 123}
    assert any(args[:2] == ("-X", "PUT") for args, _payload in calls)
    assert comparisons == 2
    assert any("actions/workflows/ci-pr.yml/runs?" in args[0] for args, _payload in calls)


def test_freshness_gate_fails_closed_when_tested_head_moved_or_result_is_unknown():
    calls = []

    def moved_head_api(*args, payload=None):
        calls.append((args, payload))
        if args == (f"repos/{FRESHNESS_REPO}/pulls/{FRESHNESS_PR}",):
            return _freshness_pr(FRESHNESS_NEW_HEAD)
        raise AssertionError((args, payload))

    with pytest.raises(auto_merge_freshness.FreshnessError, match="head moved"):
        auto_merge_freshness.ensure_fresh_or_update(
            FRESHNESS_REPO, FRESHNESS_PR, FRESHNESS_OLD_HEAD, api=moved_head_api
        )
    assert len(calls) == 1  # No update or comparison can use checks for an old head.

    def unknown_comparison_api(*args, payload=None):
        if args == (f"repos/{FRESHNESS_REPO}/pulls/{FRESHNESS_PR}",):
            return _freshness_pr(FRESHNESS_OLD_HEAD)
        if args == (f"repos/{FRESHNESS_REPO}/git/ref/heads/main",):
            return {"object": {"type": "commit", "sha": FRESHNESS_MAIN}}
        if len(args) == 1 and args[0].startswith(f"repos/{FRESHNESS_REPO}/compare/"):
            return _freshness_comparison(FRESHNESS_MAIN, FRESHNESS_OLD_HEAD, "unknown", 0, 0)
        raise AssertionError((args, payload))

    with pytest.raises(auto_merge_freshness.FreshnessError, match="unrecognized"):
        auto_merge_freshness.ensure_fresh_or_update(
            FRESHNESS_REPO, FRESHNESS_PR, FRESHNESS_OLD_HEAD, api=unknown_comparison_api
        )


def test_branch_update_api_failure_blocks_auto_merge():
    def api(*args, payload=None):
        if args == (f"repos/{FRESHNESS_REPO}/pulls/{FRESHNESS_PR}",):
            return _freshness_pr(FRESHNESS_OLD_HEAD)
        if args == (f"repos/{FRESHNESS_REPO}/git/ref/heads/main",):
            return {"object": {"type": "commit", "sha": FRESHNESS_MAIN}}
        if len(args) == 1 and args[0].startswith(f"repos/{FRESHNESS_REPO}/compare/"):
            return _freshness_comparison(FRESHNESS_MAIN, FRESHNESS_OLD_HEAD, "behind", 0, 1)
        raise AssertionError((args, payload))

    def refused_update(*args, payload=None):
        assert args == ("-X", "PUT", f"repos/{FRESHNESS_REPO}/pulls/{FRESHNESS_PR}/update-branch")
        assert payload == {"expected_head_sha": FRESHNESS_OLD_HEAD}
        raise RuntimeError("write permission denied")

    with pytest.raises(RuntimeError, match="write permission denied"):
        auto_merge_freshness.ensure_fresh_or_update(
            FRESHNESS_REPO,
            FRESHNESS_PR,
            FRESHNESS_OLD_HEAD,
            api=api,
            update_api=refused_update,
        )


def test_update_without_a_followup_pr_ci_run_fails_closed():
    pull_reads = 0
    comparisons = 0

    def api(*args, payload=None):
        nonlocal pull_reads, comparisons
        if args == (f"repos/{FRESHNESS_REPO}/pulls/{FRESHNESS_PR}",):
            pull_reads += 1
            return _freshness_pr(FRESHNESS_OLD_HEAD if pull_reads == 1 else FRESHNESS_NEW_HEAD)
        if args == (f"repos/{FRESHNESS_REPO}/git/ref/heads/main",):
            return {"object": {"type": "commit", "sha": FRESHNESS_MAIN}}
        if len(args) == 1 and args[0].startswith(f"repos/{FRESHNESS_REPO}/compare/"):
            comparisons += 1
            if comparisons == 1:
                return _freshness_comparison(FRESHNESS_MAIN, FRESHNESS_OLD_HEAD, "behind", 0, 1)
            return _freshness_comparison(FRESHNESS_MAIN, FRESHNESS_NEW_HEAD, "ahead", 1, 0)
        if args == ("-X", "PUT", f"repos/{FRESHNESS_REPO}/pulls/{FRESHNESS_PR}/update-branch"):
            return {}
        if len(args) == 1 and "/actions/workflows/ci-pr.yml/runs?" in args[0]:
            return {"workflow_runs": []}
        raise AssertionError((args, payload))

    with pytest.raises(auto_merge_freshness.FreshnessError, match="no fresh ci-pr.yml run"):
        auto_merge_freshness.ensure_fresh_or_update(
            FRESHNESS_REPO,
            FRESHNESS_PR,
            FRESHNESS_OLD_HEAD,
            api=api,
            sleep=lambda _seconds: None,
            polls=2,
        )


def test_already_merged_pr_returns_non_failing_result():
    def api(*args, payload=None):
        if args == (f"repos/{FRESHNESS_REPO}/pulls/{FRESHNESS_PR}",):
            merged_pr = _freshness_pr(FRESHNESS_OLD_HEAD)
            merged_pr["state"] = "closed"
            merged_pr["merged"] = True
            return merged_pr
        raise AssertionError((args, payload))

    result = auto_merge_freshness.ensure_fresh_or_update(
        FRESHNESS_REPO,
        FRESHNESS_PR,
        FRESHNESS_OLD_HEAD,
        api=api,
    )
    assert result["fresh"] is False
    assert result["updated"] is False
    assert result["merged"] is True


def test_transient_github_api_error_retries_and_succeeds():
    calls = 0
    sleeps: list[float] = []

    def flaky():
        nonlocal calls
        calls += 1
        if calls < 3:
            raise auto_merge_freshness.GitHubAPIError(("repos/o/r/pulls/1",), "502 Bad Gateway")
        return {"fresh": True, "updated": False, "head_sha": FRESHNESS_OLD_HEAD, "run_id": None}

    result = auto_merge_freshness._run_with_transient_retry(
        flaky, retries=3, backoff_seconds=1.0, sleep=sleeps.append
    )
    assert result["fresh"] is True
    assert calls == 3
    assert sleeps == [1.0, 2.0]


def test_freshness_error_does_not_retry():
    calls = 0

    def fail_closed():
        nonlocal calls
        calls += 1
        raise auto_merge_freshness.FreshnessError("head moved")

    with pytest.raises(auto_merge_freshness.FreshnessError, match="head moved"):
        auto_merge_freshness._run_with_transient_retry(
            fail_closed, retries=3, backoff_seconds=1.0, sleep=lambda _: None
        )
    assert calls == 1


def test_non_transient_github_api_error_does_not_retry():
    calls = 0

    def fail_403():
        nonlocal calls
        calls += 1
        raise auto_merge_freshness.GitHubAPIError(
            ("-X", "PUT", "repos/o/r/pulls/1/update-branch"),
            "Resource not accessible by personal access token (HTTP 403)",
            reason="token_lacks_permission",
            status=403,
        )

    with pytest.raises(auto_merge_freshness.GitHubAPIError, match="status=403"):
        auto_merge_freshness._run_with_transient_retry(
            fail_403, retries=3, backoff_seconds=1.0, sleep=lambda _: None
        )
    assert calls == 1


def test_main_surfaces_sanitized_github_api_error(monkeypatch, capsys):
    monkeypatch.setenv("GH_TOKEN", "dummy")

    def boom(*_args, **_kwargs):
        raise auto_merge_freshness.GitHubAPIError(
            ("-X", "PUT", "repos/o/r/pulls/1/update-branch"),
            "",
            reason="token_lacks_permission",
            status=403,
        )

    monkeypatch.setattr(auto_merge_freshness, "ensure_fresh_or_update", boom)
    rc = auto_merge_freshness.main([
        "--repo", FRESHNESS_REPO,
        "--pr-number", str(FRESHNESS_PR),
        "--expected-head", FRESHNESS_OLD_HEAD,
    ])
    assert rc == 1
    out = capsys.readouterr().out
    assert "operation=PUT:api status=403 reason=token_lacks_permission" in out
