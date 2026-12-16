"""বাংলা: দ্রুত pipeline মানে কম coverage নয়; fail-closed DAG ও একক test owner।"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from nightly_ops_support import nightly_workflow
from workflow_split_support import unified_jobs, unified_text

from scripts.ci import pr_auto_merge_freshness as auto_merge_freshness
from scripts.ci import security_gate
from scripts.ci import tiny_brain_pr_guard as guard

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/unified-pipeline.yml"
JOBS = unified_jobs()


def commands(job):
    return "\n".join(s.get("run", "") for s in JOBS[job].get("steps", []))


def ancestors(name):
    seen = set()
    def visit(node):
        parents = JOBS[node].get("needs", [])
        for parent in ([parents] if isinstance(parents, str) else parents):
            assert parent != name, "workflow dependency cycle"
            if parent not in seen:
                seen.add(parent)
                visit(parent)
    visit(name)
    return seen


def test_guardian_and_fatal_are_parallel_before_expensive_jobs():
    # Bangla (queue retired): guardian-preflight was a PR-lane no-op on main runs; the
    # main lane now hangs expensive gates directly off fatal-gate.
    assert JOBS["fatal-gate"]["needs"] == ["resolve-execution-tier"]
    for name in ("fast-gate", "runtime-readiness", "codeql", "edge-gateway-gate",
                 "syntax-and-governance-gate",
                 "render-heavy-gate-fallback", "render-heavy-gate"):
        assert "fatal-gate" in ancestors(name)
    # বাংলা: expensive siblings একে অন্যের শেষ হওয়ার জন্য অকারণে অপেক্ষা করে না।
    for name in ("codeql", "edge-gateway-gate", "syntax-and-governance-gate"):
        assert "render-heavy-gate-fallback" not in ancestors(name)
    for name in JOBS:
        ancestors(name)


# Bangla (queue retired): the PR-lane semantic-review wiring test retired with
# guardian-preflight - PR review lanes now live in ci-pr.yml (no LLM semantic gate
# on trusted main; nightly golden-eval covers evaluation).


def test_edge_gateway_has_one_owner_and_compatible_workers_types():
    assert "npm run typecheck" in commands("edge-gateway-gate")
    assert "Typecheck and test Private Core Edge Gateway" not in unified_text()
    assert any(s.get("with", {}).get("cache") == "npm" for s in JOBS["edge-gateway-gate"]["steps"]) or "npm ci" in commands("edge-gateway-gate")
    manifest = json.loads((ROOT / "infrastructure/edge-gateway/package.json").read_text())
    # বাংলা: Wrangler 4.170 changed its optional peer to types 5; pin the tested pair.
    assert manifest["devDependencies"]["@cloudflare/workers-types"] == "5.20261201.1"
    assert manifest["devDependencies"]["wrangler"] == "4.171.0"
    assert "--force" not in commands("edge-gateway-gate")
    assert "--legacy-peer-deps" not in commands("edge-gateway-gate")


def test_only_real_read_only_guards_are_parallelized():
    run = commands("syntax-and-governance-gate")
    assert "run_all_guards.py --fast --early skip --jobs 2" in run
    assert "run_all_guards.py --fast --early only --jobs 4" in commands("fatal-gate")
    assert "--full --jobs" not in run


def test_maintenance_cannot_move_main_or_mutate_frozen_source_baseline():
    report = JOBS["regenerate-architecture-gap-baseline"]
    assert report["permissions"].get("contents") == "read"
    assert all(v == "read" for v in report["permissions"].values())
    assert "architecture_gap_guardian.py --json" in commands("regenerate-architecture-gap-baseline")
    assert "git push" not in commands("regenerate-architecture-gap-baseline")
    artifact = next(s for s in report["steps"] if "upload-artifact" in s.get("uses", ""))
    assert artifact["with"]["if-no-files-found"] == "error"
    assert "${{ github.sha }}" in artifact["with"]["name"]
    # Bangla (queue retired): auto-update-open-prs retired with the queue lane.
    assert {"fatal-gate", "syntax-and-governance-gate", "edge-gateway-gate"} <= ancestors("cd-deploy")


def test_test_deduplication_preserves_cloud_and_local_coverage():
    def test_paths(text):
        return set(re.findall(r"(?:tests/|core/tests/|gateway/tests/|browser/tests/)[\w./-]+\.py", text))
    fast = test_paths(commands("fast-gate"))
    local = test_paths(next(s["run"] for s in JOBS["render-heavy-gate"]["steps"]
                            if s.get("name") == "Tier 1 — Critical Security & Architecture Guards Suite"))
    heavy = set((ROOT / "config/ci/pr-battery.args").read_text().splitlines())
    moved = {
        "tests/unit/test_telemetry_event_bus_guard.py", "tests/security/test_code_review_remediation_guards.py",
        "tests/test_satellite_workflow_triggers.py", "core/tests/agents/test_agents_unified.py",
        "tests/test_tiny_brain_guard.py", "tests/ci/test_deploy_environment_split.py",
        "tests/test_ai_semantic_pr_verifier.py", "tests/test_free_route_policy_tool.py",
        "browser/tests/test_relay_session_state.py", "browser/tests/test_relay_streaming.py",
        "browser/tests/test_relay_kill_switch.py", "gateway/tests/test_injury_hysteresis.py",
        "tests/test_web_surfaces_controls.py", "gateway/tests/test_web_engine_stream.py",
        "tests/test_web_engine_health.py", "tests/test_web_engine_providers.py",
    }
    assert moved <= fast & local
    assert not fast & heavy
    assert "tests/ci/test_pr_pipeline_efficiency.py" in fast & local
    assert "scripts/ops/wiring_atlas.py --check" not in commands("render-heavy-gate-fallback")
    for path in fast | {p for p in heavy if p.endswith(".py")}:
        assert (ROOT / path).is_file(), path


def sarif(score="7.0", *, level="warning"):
    return {"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "CodeQL", "rules": [
        {"id": "py/example", "properties": {"security-severity": score}}]}},
        "results": [{"ruleId": "py/example", "ruleIndex": 0, "level": level}]}]}


@pytest.mark.parametrize("score,expected", [("6.9", 0), ("7", 1), ("9.8", 1), ("NaN", 1), ("bad", 1), ("11", 1), (True, 1)])
def test_security_severity_threshold_and_invalid_metadata_fail_closed(tmp_path, score, expected):
    path = tmp_path / "scan.sarif"
    path.write_text(json.dumps(sarif(score)))
    assert security_gate._evaluate_sarif(path)[0] == expected


@pytest.mark.parametrize("case", ["empty_directory", "absent", "bad_json", "no_runs", "no_results", "wrong_tool", "failed_scan", "wrong_rule", "bad_index", "bad_level", "duplicate_rule", "missing_rule_id"])
def test_missing_or_corrupt_scan_never_passes(tmp_path, case):
    path = tmp_path / "scan.sarif"
    if case == "empty_directory":
        path = tmp_path
    elif case == "bad_json":
        path.write_text("{")
    elif case != "absent":
        doc = sarif("0")
        run = doc["runs"][0]
        if case == "no_runs": doc["runs"] = []
        if case == "no_results": del run["results"]
        if case == "wrong_tool": run["tool"]["driver"]["name"] = "unknown"
        if case == "failed_scan": run["invocations"] = [{"executionSuccessful": False}]
        if case == "wrong_rule": run["results"][0]["ruleId"] = "other"
        if case == "bad_index": run["results"][0]["ruleIndex"] = -1
        if case == "bad_level": run["results"][0]["level"] = "unknown"
        if case == "duplicate_rule": run["tool"]["driver"]["rules"] *= 2
        if case == "missing_rule_id": del run["tool"]["driver"]["rules"][0]["id"]
        path.write_text(json.dumps(doc))
    code, report = security_gate._evaluate_sarif(path)
    assert code == 1 and report["errors"]


def test_clean_scan_and_cli_error_report(tmp_path):
    doc = sarif()
    doc["runs"][0]["results"] = []
    path = tmp_path / "scan.sarif"
    path.write_text(json.dumps(doc))
    assert security_gate._evaluate_sarif(path)[0] == 0
    path.write_text(json.dumps(sarif("9")))
    output = tmp_path / "result.json"
    r = subprocess.run([sys.executable, str(ROOT / "scripts/ci/security_gate.py"), "--sarif", str(tmp_path),
                        "--output", str(output)], capture_output=True, text=True, timeout=10, check=False)
    assert r.returncode == 1
    assert json.loads(output.read_text())["blocking_findings"]


def test_multiple_reports_cannot_hide_a_bad_scan(tmp_path):
    clean = sarif()
    clean["runs"][0]["results"] = []
    (tmp_path / "a.sarif").write_text(json.dumps(clean))
    (tmp_path / "b.sarif").write_text(json.dumps(sarif("8.0")))
    assert security_gate._evaluate_sarif(tmp_path)[0] == 1


@pytest.mark.parametrize("states,blocked", [
    (["CHANGES_REQUESTED", "COMMENTED"], True), (["CHANGES_REQUESTED", "APPROVED"], False),
    (["DISMISSED"], False), (["APPROVED", "CHANGES_REQUESTED"], True),
])
def test_reviewer_latest_decisive_state_controls_hold(states, blocked):
    reviews = [{"state": s, "user": {"login": "reviewer"}} for s in states]
    assert bool(guard.review_block_reason("owner/repo", 1, lambda _: reviews)) == blocked


def test_reviews_paginate_and_preserve_other_reviewers_hold():
    first = [{"state": "COMMENTED", "user": {"login": "a"}}] * 99
    first += [{"state": "CHANGES_REQUESTED", "user": {"login": "b"}}]
    second = [{"state": "APPROVED", "user": {"login": "a"}}]
    calls = []
    def api(endpoint):
        calls.append(endpoint)
        return first if endpoint.endswith("=1") else second
    assert guard.review_block_reason("owner/repo", 1, api) == "changes_requested"
    assert len(calls) == 2
    assert guard.review_block_reason("owner/repo", 1, lambda _: {}) == "review_evidence_unavailable"


# Bangla (queue retired): the early-guardian heredoc test retired with the
# guardian-preflight PR lane (it only ran in PR mode; ci-pr.yml has no LLM gate).

# Bangla (queue retired): queue-check WAITING semantics retired - every PR now
# gets ci-pr.yml directly (no WAITING runs, no queue evidence aggregation).

@pytest.mark.parametrize("failure,retry", [("http 503", True), ("http 502", True),
    ("http 504", True), ("connection reset", True), ("HTTP 401", False),
    ("HTTP 403", False), ("HTTP 422", False), ("HTTP 429", False)])
def test_queue_read_transport_repairs_are_bounded(monkeypatch, failure, retry):
    from scripts.ci import sync_pr_queue_labels as queue
    calls, waits = [], []
    def read(*args, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, args[0], stderr=failure)
        return "valid response"
    monkeypatch.setattr(queue.subprocess, "check_output", read)
    monkeypatch.setattr(queue.time, "sleep", waits.append)
    if retry:
        assert queue._gh(["api", "repos/example/pulls"]) == "valid response"
        assert len(calls) == 2 and waits == [1]
    else:
        with pytest.raises(subprocess.CalledProcessError): queue._gh(["api", "repos/example/pulls"])
        assert len(calls) == 1 and not waits
    assert all(call["timeout"] == 25 for call in calls)


def test_queue_retry_never_mutates_or_retries_forever(monkeypatch):
    from scripts.ci import sync_pr_queue_labels as queue
    calls = []
    def timeout(*args, **kwargs):
        calls.append(args)
        raise subprocess.TimeoutExpired(args[0], 25)
    monkeypatch.setattr(queue.subprocess, "check_output", timeout)
    monkeypatch.setattr(queue.time, "sleep", lambda _: None)
    with pytest.raises(subprocess.TimeoutExpired): queue._gh(["api", "repos/example/pulls"])
    assert len(calls) == 2
    calls.clear()
    with pytest.raises(subprocess.TimeoutExpired): queue._gh(["api", "-X", "POST", "repos/example/pulls"])
    assert len(calls) == 1


def test_edge_metadata_approval_is_not_a_source_or_secret_allowlist(tmp_path):
    from scripts.ci import boundary_sanitization_guard as boundary
    manifest = "infrastructure/edge-gateway/package.json"
    assert boundary.surface_violation(manifest) is None
    for name in ("src/auth.ts", "package-lock.json", "package.json/secret", "../other/package.json"):
        assert boundary.surface_violation("infrastructure/edge-gateway/" + name)
    path = tmp_path / manifest
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"synthetic": "sb_" + "secret_" + "a" * 16}))
    assert any("CONTENT" in item for item in boundary.scan_file(tmp_path, manifest))


def test_hosted_only_exceptions_are_specific_and_other_heavy_jobs_stay_guarded():
    from scripts.ci import runner_hierarchy_guard as hierarchy
    for filename, job in (("codeql-weekly.yml", "analyze"), ("db-backup.yml", "backup")):
        text = (ROOT / ".github/workflows" / filename).read_text()
        block = hierarchy.split_jobs(text)[job]
        assert "hierarchy-exception:" in block and "isolated hosted" in block
    # Guard itself was NOT weakened globally to exempt arbitrary Ubuntu work.
    assert "analyze" not in hierarchy.ALLOW and "backup" not in hierarchy.ALLOW


def test_guardian_job_is_documented_and_live_contract_guard_passes():
    # বাংলা: workflow-only নাম যোগ করে SPEC parity ভাঙলে local focused suite-এই block।
    result = subprocess.run([sys.executable, str(ROOT / "scripts/agents/check_loop_contract_parity.py")],
                            cwd=ROOT, capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Loop-contract parity OK" in result.stdout


def test_sarif_failure_annotation_preserves_reason_without_source_snippet(tmp_path):
    doc = sarif("9.0")
    result = doc["runs"][0]["results"][0]
    result["message"] = {"text": "PRIVATE_SNIPPET_MUST_NOT_APPEAR"}
    result["locations"] = [{"physicalLocation": {"artifactLocation": {"uri": "src/example.ts"},
                                                  "region": {"startLine": 12}}}]
    path, output = tmp_path / "scan.sarif", tmp_path / "gate.json"
    path.write_text(json.dumps(doc))
    run = subprocess.run([sys.executable, str(ROOT / "scripts/ci/security_gate.py"),
                          "--sarif", str(path), "--output", str(output)],
                         env={**os.environ, "GITHUB_ACTIONS": "true"}, capture_output=True, text=True, timeout=10, check=False)
    assert run.returncode == 1
    assert "::error title=CodeQL security gate::" in run.stdout
    assert "PRIVATE_SNIPPET_MUST_NOT_APPEAR" not in run.stdout
    assert json.loads(output.read_text())["blocking_findings"][0]["locations"] == [{"uri": "src/example.ts", "line": 12}]
    del doc["runs"][0]["results"][0]["message"]
    doc["runs"][0]["results"][0]["ruleIndex"] = -1
    path.write_text(json.dumps(doc))
    assert security_gate._evaluate_sarif(path)[1]["errors"] == ["invalid rule index"]


def test_cancelled_runs_do_not_create_a_second_verification_failure():
    # Bangla (queue retired): no PR-verdict aggregation lane remains - landing is
    # GitHub native auto-merge in ci-pr.yml, with an explicit success gate per dependency.
    ci_pr = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    assert "codeql" in ci_pr["auto-merge"]["needs"]
    assert "verify-pr" not in JOBS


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
    dependencies = auto_merge["needs"]
    assert set(dependencies) == {"checks", "tests", "codeql", "edge-gateway", "branch-freshness"}
    for dependency in dependencies:
        assert re.search(rf"needs\.{re.escape(dependency)}\.result\s*==\s*'success'\s*&&", condition)
    assert "needs.branch-freshness.outputs.fresh == 'true'" in condition

    freshness_job = jobs["branch-freshness"]
    assert set(freshness_job["needs"]) == {"checks", "tests", "codeql", "edge-gateway"}
    assert "always()" in freshness_job["if"]  # refresh can run after a failed CI result, but never merges

    # The expression above is deliberately a strict equality check: these result
    # states must all block the job, including missing/unknown evidence.
    for dependency in dependencies:
        for result in ("failure", "cancelled", "skipped", "unknown", None):
            results = {name: "success" for name in dependencies}
            results[dependency] = result
            assert not all(results.get(name) == "success" for name in dependencies)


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


@pytest.mark.parametrize("component", ["driver", "extension_index", "extension_name", "extension_guid"])
@pytest.mark.parametrize("score,expected", [("6.9", 0), ("7.0", 1), ("9.8", 1)])
def test_structured_sarif_rule_references_keep_security_threshold(tmp_path, component, score, expected):
    doc = sarif(score)
    run = doc["runs"][0]
    result = run["results"][0]
    result.pop("ruleIndex")
    result.pop("ruleId")
    result["rule"] = {"id": "py/example", "index": 0}
    if component != "driver":
        rules = run["tool"]["driver"].pop("rules")
        run["tool"]["extensions"] = [{"name": "queries", "guid": "fixture-guid", "rules": rules}]
        result["rule"]["toolComponent"] = ({"index": 0, "name": "queries"} if component == "extension_index"
                                            else {"name": "queries"} if component == "extension_name"
                                            else {"guid": "fixture-guid"})
    path = tmp_path / "scan.sarif"
    path.write_text(json.dumps(doc))
    code, report = security_gate._evaluate_sarif(path)
    assert code == expected and not report["errors"], report
    assert len(report["blocking_findings"]) == expected


@pytest.mark.parametrize("case", ["negative_component", "boolean_component", "large_component", "wrong_component_name",
    "unknown_guid", "ambiguous_name", "conflicting_id", "conflicting_index", "boolean_rule", "wrong_rule_id",
    "empty_component", "malformed_reference"])
def test_structured_sarif_corrupt_or_ambiguous_reference_never_passes(tmp_path, case):
    doc = sarif("0")
    run = doc["runs"][0]
    rules = run["tool"]["driver"].pop("rules")
    run["tool"]["extensions"] = [{"name": "queries", "rules": rules}]
    result = run["results"][0]
    result.pop("ruleId")
    result.pop("ruleIndex")
    result["rule"] = {"id": "py/example", "index": 0, "toolComponent": {"index": 0, "name": "queries"}}
    ref = result["rule"]["toolComponent"]
    if case == "negative_component": ref["index"] = -1
    if case == "boolean_component": ref["index"] = False
    if case == "large_component": ref["index"] = 2
    if case == "wrong_component_name": ref["name"] = "unknown"
    if case == "unknown_guid": result["rule"]["toolComponent"] = {"guid": "unknown"}
    if case == "ambiguous_name":
        run["tool"]["extensions"] *= 2
        result["rule"]["toolComponent"] = {"name": "queries"}
    if case == "conflicting_id": result["ruleId"] = "other"
    if case == "conflicting_index": result["ruleIndex"] = 1
    if case == "boolean_rule":
        result["rule"]["index"] = False
        result["ruleIndex"] = 0
    if case == "wrong_rule_id": result["rule"]["id"] = "other"
    if case == "empty_component": result["rule"]["toolComponent"] = {}
    if case == "malformed_reference": result["rule"] = []
    path = tmp_path / "scan.sarif"
    path.write_text(json.dumps(doc))
    code, report = security_gate._evaluate_sarif(path)
    assert code == 1 and report["errors"], report


def test_same_rule_id_in_different_packs_resolves_only_selected_component(tmp_path):
    doc = sarif("0")
    run = doc["runs"][0]
    run["tool"]["extensions"] = [{"name": "security-pack", "rules": [
        {"id": "py/example", "properties": {"security-severity": "9"}}]}]
    run["results"] = [{"rule": {"id": "py/example", "toolComponent": {"index": 0}}}]
    path = tmp_path / "scan.sarif"
    path.write_text(json.dumps(doc))
    code, report = security_gate._evaluate_sarif(path)
    assert code == 1 and not report["errors"]
    assert report["blocking_findings"][0]["security_severity"] == 9


def test_curated_pytest_manifest_has_only_explicit_file_targets():
    # বাংলা মন্তব্য: pytest @file-এর ফাঁকা লাইন empty argv হয়ে পুরো repo collect করে।
    manifest = ROOT / "config/ci/pr-battery.args"
    lines = manifest.read_text().splitlines()
    assert lines and all(line.strip() for line in lines), "Empty pytest argument expands collection scope"
    targets = [line for line in lines if not line.startswith("-")]
    assert targets and all((ROOT / target).is_file() and target.endswith(".py") for target in targets)


def test_manifest_whitespace_cannot_collect_unlisted_tests(tmp_path):
    # বাংলা মন্তব্য: আসল manifest-এর whitespace-ই ব্যবহার করি; বাড়তি test collect হলেই fail।
    manifest_lines = (ROOT / "config/ci/pr-battery.args").read_text().splitlines()
    selected = tmp_path / "test_selected.py"
    selected.write_text("def test_selected():\n    from pathlib import Path\n    assert Path(__file__).name == 'test_selected.py'\n")
    (tmp_path / "test_unlisted.py").write_text("raise RuntimeError('UNLISTED_COLLECTION_SENTINEL')\n")
    args_file = tmp_path / "battery.args"
    whitespace_entries = [line for line in manifest_lines if not line.strip()]
    args_file.write_text("\n".join(["-q", *whitespace_entries, str(selected)]) + "\n")
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTEST_ADDOPTS="")
    result = subprocess.run([sys.executable, "-m", "pytest", "@" + str(args_file)],
                            cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout
    assert "UNLISTED_COLLECTION_SENTINEL" not in result.stdout + result.stderr


def test_main_push_ignores_housekeeping_but_keeps_governance_and_mirror():
    """বাংলা (#1373): docs/queue-only push-এ heavy pipeline নয়; PR coverage অক্ষত।"""
    doc = yaml.safe_load(WORKFLOW.read_text())
    triggers = doc.get("on", doc.get(True))
    assert triggers["push"]["paths"] == [
        "**", "!**/*.md", "!config/pr_pipeline_queue.yaml", "!scripts/ops/_INDEX.md",
        "**/AGENTS.md", ".github/**", "public-mirror/**"]
    # Bangla (queue retired, continuation of #2336): PR-mode dispatch inputs are gone;
    # PR CI = ci-pr.yml (pull_request trigger, no path filter on PR coverage).
    assert "pull_request" not in triggers
    assert not ({"pr_number", "pr_head_sha"} & set(triggers["workflow_dispatch"]["inputs"]))
    assert triggers["repository_dispatch"]["types"] == ["public-main-push"]


# Bangla (queue retired): auto-update-open-prs retired - GitHub native auto-merge
# plus the nightly pr-queue-rank-sync reconcile keep PRs fresh; no push-time Rank-1 update.


@pytest.mark.parametrize("suppress", [False, True])
def test_main_refresh_can_disable_hidden_follower_drain(monkeypatch, suppress):
    """বাংলা: দৃশ্যমান shell সীমিত করলেই নয়, sync CLI-র গোপন follower update-ও বন্ধ।"""
    from scripts.ci import sync_pr_queue_labels as queue

    entries = [{"repo": "supremeai", "pr": 1}, {"repo": "supremeai", "pr": 2}]
    monkeypatch.setattr(sys, "argv", ["sync_pr_queue_labels.py", "--live-queue"] + (
        ["--no-follower-drain"] if suppress else []))
    monkeypatch.setattr(queue, "load_live_queue", lambda: entries)
    # বাংলা (2026-12-03 লিক): main() এখন `_collect_open_prs` ডাকে (#1426) — পুরনো
    # `_collect_open_pr_labels` mock আর কাজ করত না, ফলে token-ওয়ালা sandbox-এ এই টেস্ট
    # **লাইভ repo-র label** বদলে দিত (needs-fix/needs-owner-review মুছে rank বসাত)।
    monkeypatch.setattr(queue, "_collect_open_prs", lambda repo: ({
        (repo, n): [f"queue:rank-{n}"] for n in (1, 2)}, {}) if repo == "supremeai" else ({}, {}))
    writes = []
    monkeypatch.setattr(queue, "_set_labels", lambda *args, **kwargs: writes.append(args))
    monkeypatch.setattr(queue, "_ensure_label", lambda *args, **kwargs: None)
    monkeypatch.setattr(queue, "quarantine_conflicting_entries", lambda *args: {"quarantined": [], "released": []})
    monkeypatch.setattr(queue, "wake_waiting_eligible_prs", lambda *args, **kwargs: [])
    calls = []
    monkeypatch.setattr(queue, "drain_follower_prs", lambda *args, **kwargs: calls.append(args))
    assert queue.main() == 0
    assert len(calls) == (0 if suppress else 1)
    if suppress:
        # Bangla (queue retired): the push-time composite call-site is gone; the CLI flag
        # itself stays the supported switch for any manual/nightly invocation.
        pass



# Bangla (queue retired): update-branch refresh retired with the push-time queue lane -
# PRs update via GitHub native auto-merge; the nightly pr-queue-rank-sync keeps the
# agent-facing queue SSOT reconciled.


def test_unified_pipeline_never_runs_on_pull_requests():
    """Bangla (queue retired): unified-pipeline is trusted-main only - every root job
    gates on push/schedule/dispatch/repository_dispatch; PR CI lives in ci-pr.yml."""
    for name, job in JOBS.items():
        cond = " ".join(str(job.get("if", "")).split())
        assert "pull_request" not in cond, name
    for name in ("warning-summary", "sle-receipt"):
        cond = " ".join(str(JOBS[name]["if"]).split())
        assert "resolve-execution-tier" in JOBS[name]["needs"], name
        assert "is_pr" not in cond, name
    # Bangla: drift check + cleanup run on every main-lane event (push/schedule/dispatch)
    drift = " ".join(str(JOBS["sync-deployment-config-check"]["if"]).split())
    cleanup_if = " ".join(str(JOBS["cleanup-pipeline-logs"]["if"]).split())
    assert "!cancelled()" in drift and "!cancelled()" in cleanup_if
    assert "pull_request" not in cleanup_if
    assert "refs/heads/main" in cleanup_if


def test_live_golden_eval_runs_in_nightly_ops():
    assert "golden-eval-harness" not in JOBS
    assert "golden-eval-gate" not in JOBS
    ops_jobs = nightly_workflow()["jobs"]
    gate = ops_jobs["golden-eval-gate"]
    assert "golden-eval-harness" in gate["needs"]
    assert "!cancelled()" in gate["if"]
    assert "needs.golden-eval-harness.result == 'success'" in gate["if"]
    step = next(s for s in gate["steps"] if s.get("name", "").startswith("Live golden eval"))
    assert "::error title=Live golden eval config error::" in step["run"]


# Bangla (queue retired): typed CI-hold recovery retired with the push-time queue lane -
# PR CI reruns happen naturally on new pushes via ci-pr.yml (concurrency cancel-in-progress).


def _ancestors(jobs: dict, job_id: str) -> set[str]:
    seen: set[str] = set()
    stack = list(jobs[job_id].get("needs") or [])
    while stack:
        dep = stack.pop()
        if dep not in seen:
            seen.add(dep)
            stack.extend(jobs[dep].get("needs") or [])
    return seen


def test_heavy_battery_never_waits_for_tier1_gates_even_transitively():
    """বাংলা (P2): Heavy-fallback সরাসরি fatal+guardian-এ বাঁধা ছিল, কিন্তু render-ci job (PR-এ সবসময় skip)
    fast/runtime-এর অপেক্ষা করত — তাই Heavy ঘুরপথে ~৬৭s বসে থাকত। verify-pr তবু সবার পাস চায়।"""
    jobs = unified_jobs()
    tier1 = {"fast-gate", "runtime-readiness", "syntax-and-governance-gate", "edge-gateway-gate", "codeql"}
    assert not (_ancestors(jobs, "render-heavy-gate-fallback") & tier1)
    # Bangla (queue retired): verify-pr aggregation lane retired; the PR battery itself
    # runs in ci-pr.yml tests - the render-ci heavy lane remains nightly/dispatch-only.
    assert "verify-pr" not in jobs


def test_duplicate_guard_runs_once_per_pr_and_stays_fail_closed():
    """বাংলা (P3): PR-এ jscpd একবারই — runtime-readiness-এর fail-closed step; roster-এর local-lane
    (`--allow-missing-engine`, loud-skip) entry PR lane-এ বাদ, local/nightly lane-এ থাকে।"""
    import os

    from scripts.ci import run_all_guards

    steps = [s for s in unified_jobs()["runtime-readiness"]["steps"] if "detect_new_duplicates.py" in str(s.get("run", ""))]
    assert len(steps) == 1 and "--allow-missing-engine" not in steps[0]["run"] and "--max-new 0" in steps[0]["run"]
    entry = ["python", "scripts/ci/detect_new_duplicates.py", "--allow-missing-engine"]
    assert entry in run_all_guards.GUARDS and entry in run_all_guards.PR_GATE_DEDICATED
    env = dict(os.environ, GITHUB_EVENT_NAME="pull_request")
    assert run_all_guards.is_pr_lane(env) and not run_all_guards.is_pr_lane({"GITHUB_EVENT_NAME": "schedule"})


def test_pr_lane_roster_listing_omits_only_the_dedicated_duplicate_entry(monkeypatch, capsys):
    from scripts.ci import run_all_guards

    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    run_all_guards.main(["--fast", "--no-path-filter", "--list"])
    nightly = capsys.readouterr().out.splitlines()
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    run_all_guards.main(["--fast", "--no-path-filter", "--list"])
    pr = capsys.readouterr().out.splitlines()
    dropped = set(nightly) - set(pr)
    assert dropped <= {"python scripts/ci/detect_new_duplicates.py --allow-missing-engine",
                       "python scripts/ops/generate_script_index.py --check"}
    assert "python scripts/ci/detect_new_duplicates.py --allow-missing-engine" in dropped
