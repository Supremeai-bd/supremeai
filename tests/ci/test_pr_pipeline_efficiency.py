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

from ops.ci import security_gate
from ops.ci import tiny_brain_pr_guard as guard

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
    assert JOBS["fatal-gate"]["needs"] == ["resolve-execution-tier"]
    assert "fatal-gate" in ancestors("cd-deploy")
    for name in JOBS:
        ancestors(name)


def test_edge_gateway_has_one_owner_and_compatible_workers_types():
    ci_pr = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    edge_run = "\n".join(s.get("run", "") for s in ci_pr["edge-gateway"]["steps"])
    assert "npm run typecheck" in edge_run
    assert "Typecheck and test Private Core Edge Gateway" not in unified_text()
    assert any(s.get("with", {}).get("cache") == "npm" for s in ci_pr["edge-gateway"]["steps"]) or "npm ci" in edge_run
    manifest = json.loads((ROOT / "infra/edge-gateway/package.json").read_text())
    assert manifest["devDependencies"]["@cloudflare/workers-types"] == "5.20261201.1"
    assert manifest["devDependencies"]["wrangler"] == "4.171.0"
    assert "--force" not in edge_run
    assert "--legacy-peer-deps" not in edge_run


def test_only_real_read_only_guards_are_parallelized():
    ci_pr = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    checks_run = "\n".join(s.get("run", "") for s in ci_pr["checks"]["steps"])
    assert "run_all_guards.py --fast --early skip --jobs 2" in checks_run
    assert "run_all_guards.py --fast --early only --jobs 4" in commands("fatal-gate")
    assert "--full --jobs" not in checks_run


def test_maintenance_cannot_move_main_or_mutate_frozen_source_baseline():
    report = yaml.safe_load((ROOT / ".github/workflows/_ci-mirror-sync.yml").read_text())["jobs"]["regenerate-architecture-gap-baseline"]
    report_commands = "\n".join(step.get("run", "") for step in report["steps"])
    assert report["permissions"].get("contents") == "read"
    assert all(v == "read" for v in report["permissions"].values())
    assert "architecture_gap_guardian.py --json" in report_commands
    assert "git push" not in report_commands
    artifact = next(s for s in report["steps"] if "upload-artifact" in s.get("uses", ""))
    assert artifact["with"]["if-no-files-found"] == "error"
    assert "${{ github.sha }}" in artifact["with"]["name"]
    assert {"fatal-gate"} <= ancestors("cd-deploy")


def test_test_deduplication_preserves_cloud_and_local_coverage():
    def test_paths(text):
        return set(re.findall(r"(?:tests/|core/tests/|gateway/tests/|browser/tests/)[\w./-]+\.py", text))
    ci_pr = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    guards_run = "\n".join(s.get("run", "") for s in ci_pr["tests"]["steps"])
    heavy = set((ROOT / "config/ci/pr-battery.args").read_text().splitlines())
    assert not (test_paths(guards_run) & heavy)
    for path in {p for p in heavy if p.endswith(".py")}:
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
    r = subprocess.run([sys.executable, str(ROOT / "ops/ci/security_gate.py"), "--sarif", str(tmp_path),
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
    from ops.ci import sync_pr_queue_labels as queue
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
    from ops.ci import sync_pr_queue_labels as queue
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
    from ops.ci import boundary_sanitization_guard as boundary
    manifest = "infrastructure/edge-gateway/package.json"
    assert boundary.surface_violation(manifest) is None
    for name in ("src/auth.ts", "package-lock.json", "package.json/secret", "../other/package.json"):
        assert boundary.surface_violation("infrastructure/edge-gateway/" + name)
    path = tmp_path / manifest
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"synthetic": "sb_" + "secret_" + "a" * 16}))
    assert any("CONTENT" in item for item in boundary.scan_file(tmp_path, manifest))


def test_hosted_only_exceptions_are_specific_and_other_heavy_jobs_stay_guarded():
    from ops.ci import runner_hierarchy_guard as hierarchy
    text = (ROOT / ".github/workflows/ops-maintenance.yml").read_text(encoding="utf-8")
    jobs = hierarchy.split_jobs(text)
    assert "codeql-weekly" in jobs and "db-backup" in jobs
    # Guard itself was NOT weakened globally to exempt arbitrary Ubuntu work.
    assert "analyze" not in hierarchy.ALLOW and "backup" not in hierarchy.ALLOW


def test_guardian_job_is_documented_and_live_contract_guard_passes():
    # বাংলা: workflow-only নাম যোগ করে SPEC parity ভাঙলে local focused suite-এই block।
    result = subprocess.run([sys.executable, str(ROOT / "ops/agents/check_loop_contract_parity.py")],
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
    run = subprocess.run([sys.executable, str(ROOT / "ops/ci/security_gate.py"),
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


def test_pr_rank_selection_excludes_forks_and_keeps_queue_hold_skips_rerunnable():
    workflow = (ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8")
    # P1 (owner decision 2026-12-27): per-PR concurrency cancels stale same-PR
    # runs; Rank-1 is API-ranked in rank-gate (global serial lane retired).
    assert "group: ci-pr-${{ github.event.pull_request.number || github.run_id }}" in workflow
    assert "cancel-in-progress: true" in workflow or "vars.CORE_CI_AUTOFIX_CONTINUE" in workflow  # বাংলা (Phase 0.5): vars-gated cancel — var unset হলে default true (একই চুক্তি)
    assert 'if [ "$OWNER_HELD" = "true" ]; then' in workflow
    assert "needs.trivy.result == 'success'" in workflow
    assert "needs.osv-pr.result == 'success'" in workflow


def test_cancelled_runs_do_not_create_a_second_verification_failure():
    # Bangla (queue retired): no PR-verdict aggregation lane remains - landing is
    # GitHub native auto-merge in ci-pr.yml, with an explicit success gate per dependency.
    ci_pr = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    assert "codeql" in ci_pr["auto-merge"]["needs"]
    assert "verify-pr" not in JOBS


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
        "**", "!**/*.md", "!config/pr_pipeline_queue.yaml", "!ops/ops/_INDEX.md",
        "**/AGENTS.md", ".github/**", "!public-mirror/**"]
    # Bangla (queue retired, continuation of #2336): PR-mode dispatch inputs are gone;
    # PR CI = ci-pr.yml (pull_request trigger, no path filter on PR coverage).
    assert "pull_request" not in triggers
    assert not ({"pr_number", "pr_head_sha"} & set(triggers["workflow_dispatch"]["inputs"]))
    assert triggers["repository_dispatch"]["types"] == ["public-main-push"]
    for lane in ("ops-maintenance.yml", "unified-pipeline.yml"):
        lane_doc = yaml.safe_load((ROOT / ".github/workflows" / lane).read_text(encoding="utf-8"))
        lane_triggers = lane_doc.get("on", lane_doc.get(True))
        assert "schedule" in lane_triggers
        assert "pull_request" not in lane_triggers


# Bangla (queue retired): auto-update-open-prs retired - GitHub native auto-merge
# plus the nightly pr-queue-rank-sync reconcile keep PRs fresh; no push-time Rank-1 update.


@pytest.mark.parametrize("suppress", [False, True])
def test_main_refresh_can_disable_hidden_follower_drain(monkeypatch, suppress):
    """বাংলা: দৃশ্যমান shell সীমিত করলেই নয়, sync CLI-র গোপন follower update-ও বন্ধ।"""
    from ops.ci import sync_pr_queue_labels as queue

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
    """Bangla: unified-pipeline is trusted-main only; PR CI lives in ci-pr.yml and public-main-push
    repository_dispatch is isolated to mirror-sync.yml."""
    for name, job in JOBS.items():
        cond = " ".join(str(job.get("if", "")).split())
        assert "pull_request" not in cond, name
    for name in ("warning-summary", "sle-receipt"):
        cond = " ".join(str(JOBS[name]["if"]).split())
        assert "resolve-execution-tier" in JOBS[name]["needs"], name
        assert "is_pr" not in cond, name
    # Bengali: maintenance is no longer part of the deploy graph; it retains its own main-only
    # reusable job conditions and is excluded on explicit rollback dispatches.
    ops = yaml.safe_load((ROOT / ".github/workflows/_ci-ops-sync.yml").read_text())["jobs"]
    drift = " ".join(str(ops["sync-deployment-config-check"]["if"]).split())
    cleanup_if = " ".join(str(ops["cleanup-pipeline-logs"]["if"]).split())
    assert "workflow_dispatch" in drift and "inputs.rollback_service == 'none'" in drift
    assert "workflow_dispatch" in cleanup_if and "inputs.rollback_service == 'none'" in cleanup_if
    assert "pull_request" not in cleanup_if and "refs/heads/main" in cleanup_if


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
# PR CI reruns happen naturally on new pushes via the per-PR canceling ci-pr.yml concurrency (P1).


def _ancestors(jobs: dict, job_id: str) -> set[str]:
    seen: set[str] = set()
    stack = list(jobs[job_id].get("needs") or [])
    while stack:
        dep = stack.pop()
        if dep not in seen:
            seen.add(dep)
            stack.extend(jobs[dep].get("needs") or [])
    return seen


def test_required_ci_and_security_gates_stay_in_the_rank_one_lane():
    ci_pr = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))
    jobs = ci_pr["jobs"]
    # P1: per-PR group + cancel stale same-PR runs (serial lane retired 2026-12-27),
    # with offload-mode pull_request_review isolated so approvals never cancel in-flight dispatch.
    assert ci_pr["concurrency"]["group"] == (
        "ci-pr-${{ github.event.pull_request.number || github.run_id }}"
        "${{ (github.event_name == 'pull_request_review' && vars.CORE_CI_OFFLOAD_MODE == 'offload') && '-review' || '' }}"
    )
    _cancel = ci_pr["concurrency"]["cancel-in-progress"]
    assert _cancel is True or _cancel == "${{ vars.CORE_CI_AUTOFIX_CONTINUE != 'true' }}"  # বাংলা (Phase 0.5): vars-gated default-true

    expected_needs = {
        "checks": ["rank-gate", "fast-preflight", "priority-retry", "autofix-preflight"],
        "tests": ["rank-gate", "fast-preflight", "priority-retry", "autofix-preflight"],
        "codeql": ["rank-gate", "fast-preflight", "priority-retry", "autofix-preflight"],
        "edge-gateway": ["rank-gate", "fast-preflight", "priority-retry", "autofix-preflight"],
        "trivy": ["rank-gate", "autofix-preflight"],
        "osv-pr": ["rank-gate", "autofix-preflight"],
    }
    for job_name, dependencies in expected_needs.items():
        assert jobs[job_name]["needs"] == dependencies
        assert "needs.rank-gate.outputs.is_rank_1 == 'true'" in jobs[job_name]["if"]
        # Unknown/unmapped prior failures disable only the targeted retry, never
        # the ordinary rank-gated checks, test, security, or merge lane.
        assert "priority-retry.outputs.has_retries" not in jobs[job_name]["if"]

    retry_steps = jobs["priority-retry"]["steps"]
    retry_checkout = next(step for step in retry_steps if step.get("uses", "").startswith("actions/checkout@"))
    assert retry_checkout["with"]["persist-credentials"] is False
    assert "verify-pr" not in unified_jobs()


def test_ai_review_job_feeds_the_collective_verdict_into_rank_gate():
    """owner 2026-12-21: ai-review আগে rank-gate চলে — precheck একই রানে verdict পায়।

    Job fail-open (কখনো লাল নয়); verdict অনুপস্থিত/ঝুঁকিমুক্ত নয় বলেই precheck
    fail-closed hold করে — admin manually approve শুধু ওই দুই অবস্থায়।
    """
    ai_wf = yaml.safe_load((ROOT / ".github/workflows/pr-ai-review.yml").read_text(encoding="utf-8"))
    ai_review = ai_wf["jobs"]["ai-review"]
    assert "needs" not in ai_review
    assert ai_review["permissions"]["pull-requests"] == "write"
    cond = " ".join(ai_review["if"].split())
    assert "!github.event.pull_request.draft" in cond
    # fork PR-ও ধরা হয় (head.repo filter নেই) — token read-only হলে comment ব্যর্থ,
    # fail-open exit 0; verdict না পেলে precheck-ই admin hold করে।
    assert "head.repo.full_name" not in cond
    run = next(step["run"] for step in ai_review["steps"] if "run" in step)
    assert "ai_pr_review.py --pr" in run
    checkout = next(step for step in ai_review["steps"] if step.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["ref"] == "main"  # trusted main — PR-authored কোড চলে না
    assert checkout["with"]["persist-credentials"] is False


def test_duplicate_guard_runs_once_per_pr_and_stays_fail_closed():
    import os

    from ops.ci import run_all_guards

    ci_pr = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    steps = [s for s in ci_pr["checks"]["steps"] if "detect_new_duplicates.py" in str(s.get("run", ""))]
    assert len(steps) == 1 and "--allow-missing-engine" not in steps[0]["run"] and "--max-new 0" in steps[0]["run"]
    entry = ["python", "ops/ci/detect_new_duplicates.py", "--allow-missing-engine"]
    assert entry in run_all_guards.GUARDS and entry in run_all_guards.PR_GATE_DEDICATED
    env = dict(os.environ, GITHUB_EVENT_NAME="pull_request")
    assert run_all_guards.is_pr_lane(env) and not run_all_guards.is_pr_lane({"GITHUB_EVENT_NAME": "schedule"})


def test_pr_lane_roster_listing_omits_only_the_dedicated_duplicate_entry(monkeypatch, capsys):
    from ops.ci import run_all_guards

    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    run_all_guards.main(["--fast", "--no-path-filter", "--list"])
    nightly = capsys.readouterr().out.splitlines()
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    run_all_guards.main(["--fast", "--no-path-filter", "--list"])
    pr = capsys.readouterr().out.splitlines()
    dropped = set(nightly) - set(pr)
    assert dropped <= {"python ops/ci/detect_new_duplicates.py --allow-missing-engine",
                       "python scripts/ops/generate_script_index.py --check"}
    assert "python ops/ci/detect_new_duplicates.py --allow-missing-engine" in dropped
