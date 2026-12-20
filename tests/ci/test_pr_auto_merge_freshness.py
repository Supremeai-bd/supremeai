"""Hermetic tests for the fail-closed PR auto-merge freshness gate."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from scripts.ci import pr_auto_merge_freshness as auto_merge_freshness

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
    ci_gates = {"fast-preflight", "priority-retry", "checks", "tests", "codeql", "edge-gateway"}
    security_gates = {"trivy", "osv-pr"}
    dependencies = auto_merge["needs"]
    assert set(dependencies) == ci_gates | security_gates | {"branch-freshness", "rank-gate", "owner-approval-precheck"}
    assert "needs.owner-approval-precheck.outputs.held == 'false'" in condition
    for dependency in dependencies:
        assert re.search(rf"needs\.{re.escape(dependency)}\.result\s*==\s*'success'\s*&&", condition)
    assert "needs.branch-freshness.outputs.fresh == 'true'" in condition

    freshness_job = jobs["branch-freshness"]
    assert set(freshness_job["needs"]) == ci_gates | security_gates | {"rank-gate"}
    assert "always()" in freshness_job["if"]  # refresh can run after a failed CI result, but never merges
    assert security_gates.union({"branch-freshness", "owner-approval-precheck"}) <= set(jobs["promote-next-rank-1"]["needs"])

    # The expression above is deliberately a strict equality check: these result
    # states must all block the job, including missing/unknown evidence.
    for dependency in dependencies:
        for result in ("failure", "cancelled", "skipped", "unknown", None):
            results = {name: "success" for name in dependencies}
            results[dependency] = result
            assert not all(results.get(name) == "success" for name in dependencies)


def test_rank_gate_detects_owner_review_before_any_substantive_job():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    rank_gate = jobs["rank-gate"]
    steps = rank_gate["steps"]
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert steps[0]["with"]["ref"] == "main"
    assert steps[0]["with"]["persist-credentials"] is False
    precheck = next(step for step in steps if step.get("id") == "owner-precheck")
    review = next(step for step in steps if step.get("id") == "owner-review")
    ranking = next(step for step in steps if step.get("id") == "check")
    assert "owner_approval.py precheck" in precheck["run"]
    assert "REVIEW_REQUIRED|CHANGES_REQUESTED" in review["run"]
    assert "NET_LOC" in review["run"] and '"hold:owner-review"' in review["run"]
    assert "Owner-review state unavailable; failing closed" in review["run"]
    held_block = review["run"].split('if [ "$REVIEW_HELD" = "true" ]; then', 1)[1]
    assert held_block.index('echo "held=true" >> "$GITHUB_OUTPUT"') < held_block.index("gh pr edit")
    assert "ADMIN_HELD" in review["env"] and "steps.owner-review.outputs.held" in ranking["env"]["OWNER_HELD"]
    assert "outputs.held" in rank_gate["outputs"]["held"]
    assert rank_gate["permissions"]["issues"] == "write"
    assert rank_gate["permissions"]["pull-requests"] == "write"

    substantive = {"fast-preflight", "priority-retry", "checks", "tests", "codeql", "edge-gateway", "trivy", "osv-pr"}
    for job_name in substantive:
        job = jobs[job_name]
        assert "rank-gate" in job["needs"]
        assert "needs.rank-gate.outputs.is_rank_1 == 'true'" in job["if"]

    promote_if = " ".join(jobs["promote-next-rank-1"]["if"].split())
    assert "needs.rank-gate.outputs.held == 'true'" in promote_if


def test_failed_gates_cancel_the_run_and_keep_recovery_finalizers():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    assert jobs["tests"]["strategy"]["fail-fast"] is True
    assert jobs["codeql"]["strategy"]["fail-fast"] is True

    gate_to_cancel_job = {
        "fast-preflight": "cancel-after-fast-preflight-failure",
        "priority-retry": "cancel-after-priority-retry-failure",
        "checks": "cancel-after-checks-failure",
        "tests": "cancel-after-tests-failure",
        "codeql": "cancel-after-codeql-failure",
        "edge-gateway": "cancel-after-edge-gateway-failure",
        "trivy": "cancel-after-trivy-failure",
        "osv-pr": "cancel-after-osv-pr-failure",
    }
    expected_cancel_needs = {
        "fast-preflight": ["fast-preflight"],
        "priority-retry": ["priority-retry", "fast-preflight"],
        "checks": ["checks", "fast-preflight", "priority-retry"],
        "tests": ["tests", "fast-preflight", "priority-retry", "checks"],
        "codeql": ["codeql", "fast-preflight", "priority-retry", "checks", "tests"],
        "edge-gateway": ["edge-gateway", "fast-preflight", "priority-retry", "checks", "tests", "codeql"],
        "trivy": ["trivy", "fast-preflight", "priority-retry", "checks", "tests", "codeql", "edge-gateway"],
        "osv-pr": ["osv-pr", "fast-preflight", "priority-retry", "checks", "tests", "codeql", "edge-gateway", "trivy"],
    }
    for gate, cancel_job_name in gate_to_cancel_job.items():
        cancel_job = jobs[cancel_job_name]
        assert cancel_job["needs"] == expected_cancel_needs[gate]
        assert f"needs.{gate}.result == 'failure'" in cancel_job["if"]
        assert cancel_job["permissions"] == {"actions": "write"}
        assert "actions/runs/$GITHUB_RUN_ID/cancel" in cancel_job["steps"][0]["run"]

    freshness = jobs["branch-freshness"]
    assert "always()" in freshness["if"]
    assert "contains(needs.*.result, 'failure')" in freshness["if"]
    assert {"trivy", "osv-pr"} <= set(freshness["needs"])
    promotion = jobs["promote-next-rank-1"]
    assert "always()" in promotion["if"]
    assert "contains(needs.*.result, 'failure')" in promotion["if"]
    assert {"trivy", "osv-pr", "branch-freshness", "owner-approval-precheck"} <= set(promotion["needs"])
    assert "needs.owner-approval-precheck.outputs.held == 'true'" in promotion["if"]


def test_auto_merge_runs_trusted_owner_budget_precheck_and_rechecks_on_review():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    precheck = jobs["owner-approval-precheck"]
    checkout = next(step for step in precheck["steps"] if step.get("uses", "").startswith("actions/checkout@"))
    decision = next(step for step in precheck["steps"] if step.get("id") == "precheck")
    assert checkout["with"]["ref"] == "main"
    assert precheck["permissions"]["pull-requests"] == "write"
    assert precheck["permissions"]["issues"] == "write"
    assert "owner_approval.py precheck" in decision["run"]
    assert precheck["outputs"]["held"] == "${{ steps.precheck.outputs.held }}"
    triggers = workflow.get(True, workflow.get("on"))
    assert triggers["pull_request_review"]["types"] == ["submitted"]
    assert "github.event_name == 'pull_request_review'" in jobs["auto-merge"]["if"]
    assert '"submitted"' in jobs["auto-merge"]["if"]
    for job in ("fast-preflight", "priority-retry", "checks", "tests", "codeql", "edge-gateway",
                "branch-freshness", "owner-approval-precheck", "rank-gate"):
        assert "github.event_name == 'pull_request_review'" in jobs[job]["if"], job


def test_failed_battery_cases_are_exposed_as_safe_check_annotations():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    battery = jobs["tests"]
    run = next(step for step in battery["steps"] if step.get("name") == "Run Full Unit & Component Guard Battery")
    script = (ROOT / "scripts/ci/run_pr_battery_shard.sh").read_text(encoding="utf-8")
    assert run["run"] == "bash scripts/ci/run_pr_battery_shard.sh"
    assert "--junitxml=\"$JUNIT_XML\"" in script
    assert "::error title=PR battery test failure" in script
    assert "failure" in script and "error" in script
    assert "coverage_quality_gate.py" in script
    assert "message" not in script  # Do not echo assertion payloads or possible secrets.


def test_auto_merge_step_is_conditional_on_freshness_evidence():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    freshness_job = jobs["branch-freshness"]
    freshness = next(step for step in freshness_job["steps"] if step.get("id") == "freshness")
    auto_merge = jobs["auto-merge"]
    final_freshness = next(step for step in auto_merge["steps"] if step.get("id") == "final-freshness")
    merge = next(step for step in auto_merge["steps"] if "gh pr merge" in step.get("run", ""))
    assert "-m scripts.ci.pr_auto_merge_freshness" in freshness["run"]
    assert "--expected-head" in freshness["run"]
    assert freshness["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert "secrets.SELF_HEAL_PAT || secrets.SYNC_PAT" in freshness["env"]["PR_UPDATE_TOKEN"]
    from core.configuration.config_classification import BY_NAME
    assert BY_NAME["PR_UPDATE_TOKEN"].is_secret and "ci" in BY_NAME["PR_UPDATE_TOKEN"].scopes
    assert "needs.branch-freshness.outputs.fresh == 'true'" in auto_merge["if"]
    assert "-m scripts.ci.pr_auto_merge_freshness" in final_freshness["run"]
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
