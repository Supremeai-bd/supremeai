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

from scripts.ci import security_gate
from scripts.ci import tiny_brain_pr_guard as guard
from nightly_ops_support import nightly_workflow  # noqa: E402 — split nightly workflow loader
from workflow_split_support import unified_jobs, unified_text  # noqa: E402 — unified umbrella + _ci-*.yml অংশ (একই রান)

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
    assert JOBS["guardian-preflight"]["needs"] == ["resolve-execution-tier"]
    assert JOBS["fatal-gate"]["needs"] == ["resolve-execution-tier"]
    for name in ("fast-gate", "runtime-readiness", "codeql", "edge-gateway-gate",
                 "syntax-and-governance-gate",
                 "render-heavy-gate-fallback", "render-heavy-gate"):
        assert {"guardian-preflight", "fatal-gate"} <= ancestors(name)
    # বাংলা: expensive siblings একে অন্যের শেষ হওয়ার জন্য অকারণে অপেক্ষা করে না।
    for name in ("codeql", "edge-gateway-gate", "syntax-and-governance-gate"):
        assert "render-heavy-gate-fallback" not in ancestors(name)
    for name in JOBS:
        ancestors(name)


def test_semantic_review_is_early_trusted_and_not_duplicated():
    early = JOBS["guardian-preflight"]
    checkout = early["steps"][0]
    assert checkout["with"]["ref"] == "${{ needs.resolve-execution-tier.outputs.pr_base_sha }}"
    assert checkout["with"]["persist-credentials"] is False
    assert all(value == "read" for value in early["permissions"].values())
    names = [s.get("name", "") for s in early["steps"]]
    assert names.index("Guardian eligibility report before expensive verification") < names.index("Load active LLM keys from Infisical")
    assert "ai_semantic_pr_verifier.py --pr" in commands("guardian-preflight")
    assert "ai_semantic_pr_verifier.py --pr" not in commands("runtime-readiness")
    knowledge = next(s for s in early["steps"] if s.get("name", "").startswith("Verify AI decision records"))
    assert knowledge["working-directory"] == "_verifier-base"
    assert knowledge["continue-on-error"] is True
    assert names.index("Load active LLM keys from Infisical") < names.index(knowledge["name"])
    assert "verify_decision_records.py --pr" not in commands("runtime-readiness")
    assert "guardian-preflight" in JOBS["cancel-on-tier1-fail"]["needs"]
    assert "gh run cancel" in commands("cancel-on-tier1-fail")
    # বাংলা (#2197 follow-up): WAITING রানে বাতিল করার মতো কিছু চলে না — fail-fast শুধু Rank-1 রানে।
    assert "resolve-execution-tier" in JOBS["cancel-on-tier1-fail"]["needs"]
    assert "queue_eligible == 'true'" in JOBS["cancel-on-tier1-fail"]["if"]


def test_codeql_is_mandatory_in_aggregate_and_landing_policy():
    assert "codeql" in JOBS["verify-pr"]["needs"]
    assert "codeql" in JOBS["ai-evaluate-and-approve"]["needs"]
    assert "--sarif sarif-results" in commands("codeql")
    assert not any(s.get("continue-on-error") for s in JOBS["codeql"]["steps"])
    analyze = next(s for s in JOBS["codeql"]["steps"] if s.get("name") == "Perform CodeQL Analysis")
    assert analyze["with"]["output"] == "sarif-results"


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
    queue = commands("auto-update-open-prs")
    assert "--live-queue" in queue and "--next-pr" in queue
    assert "git push" not in queue and "git commit" not in queue
    assert JOBS["auto-update-open-prs"]["concurrency"]["cancel-in-progress"] is False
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


@pytest.mark.parametrize("case,rc", [("ready", 0), ("owner", 0), ("hold", 1), ("review", 1), ("api_error", 1), ("changed", 1)])
def test_early_guardian_blocks_before_secrets_without_approving_merge(tmp_path, case, rc):
    # বাংলা: real workflow heredoc চালাই; network/secret/action নয়, trusted policy seam mock।
    directory = tmp_path / "scripts/ci"
    directory.mkdir(parents=True)
    source = f'''class BlockLanding(ValueError): pass
HOLD_LABELS = {{"hold:needs-fix"}}
def read_api(endpoint): return {{}}
def _current_pr(number, **kwargs):
    if {case!r} == "api_error": raise OSError("offline")
    if {case!r} == "changed": raise BlockLanding("pr_head_changed")
    return {{"labels": [{{"name": "hold:needs-fix"}}] if {case!r} == "hold" else [], "changed_files": 1}}
def review_block_reason(*args): return "changes_requested" if {case!r} == "review" else None
def _changed_paths(*args):
    if {case!r} == "review": raise BlockLanding("changes_requested")
    return {{"docs/a.md"}}
def classify_tier(paths): return ("red" if {case!r} == "owner" else "green"), []
def is_unverified_bridge_pr(pr): return False
'''
    # _current_pr নতুন trusted policy-তে review helper-ও enforce করে।
    source = source.replace('    return {"labels":', '    if '+repr(case)+' == "review": raise BlockLanding("changes_requested")\n    return {"labels":')
    (directory / "tiny_brain_pr_guard.py").write_text(source)
    step = next(s for s in JOBS["guardian-preflight"]["steps"] if s.get("name", "").startswith("Guardian eligibility"))
    body = "\n".join(step["run"].splitlines()[1:-1])
    summary = tmp_path / "summary"
    env = {**os.environ, "PR_NUMBER": "1", "GITHUB_REPOSITORY": "owner/repo", "EXPECTED_HEAD_SHA": "a"*40,
           "EXPECTED_BASE_SHA": "b"*40, "TESTED_MERGE_SHA": "c"*40, "GITHUB_STEP_SUMMARY": str(summary)}
    r = subprocess.run([sys.executable, "-c", body], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=10, check=False)
    assert r.returncode == rc, r.stderr
    report = json.loads(r.stdout.splitlines()[0])
    assert report["decision"] in {"READY_FOR_CHECKS", "BLOCKED"}
    assert "not merge approval" in summary.read_text()
    if case == "owner": assert report["owner_review_required"] is True
    if case == "hold": assert report["reason"] == "active_review_hold"


@pytest.mark.parametrize("mode,eligible,rc", [
    ("head", "true", 0), ("other", "false", 0), ("blocked", "false", 0),
    ("offline", None, 1), ("label_error", None, 1),
])
def test_queue_wait_is_not_a_failure_or_verification(tmp_path, mode, eligible, rc):
    # বাংলা: real workflow shell; trusted helper CLI mocked, network/queue writes নয়।
    step = next(s for s in JOBS["resolve-execution-tier"]["steps"] if s.get("id") == "queue-check")
    fake = tmp_path / "python3"
    fake.write_text("#!/usr/bin/env python3\n" + '''import os, sys
args = sys.argv[1:]
mode = os.environ['MODE']
log = os.environ['CALL_LOG']
if args[:1] == ['-m']:
    sys.exit(0)  # pip install — queue helper নয়
with open(log, 'a') as stream:
    stream.write(' '.join(args) + chr(10))
# বাংলা (#1468): --sync-after-check চুক্তি — evidence/label ব্যর্থ = exit 2 (WAITING নয়)।
if mode in ('offline', 'label_error'):
    sys.exit(2)
if '--check-pr' in args:
    sys.exit(0 if mode == 'head' else 1)
''')
    # Use absolute interpreter to avoid recursion through the mocked executable.
    fake.write_text(fake.read_text().replace("#!/usr/bin/env python3", "#!" + sys.executable, 1))
    fake.chmod(0o755)
    output, summary = tmp_path / "outputs", tmp_path / "summary"
    env = {**os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"], "MODE": mode,
           "PR_NUMBER": "1147", "GITHUB_REPOSITORY": "Supremeai-bd/supremeai", "CAN_LABEL": "true",
           "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(summary),
           "CALL_LOG": str(tmp_path / "calls")}
    result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env,
                            capture_output=True, text=True, timeout=10, check=False)
    assert (result.returncode != 0) == (rc != 0), result.stderr
    # বাংলা (#1468): live queue একবারই লোড — verdict + sync একই call-এ।
    calls = (tmp_path / "calls").read_text().splitlines()
    assert len(calls) == 1 and "--sync-after-check" in calls[0] and "--check-pr 1147" in calls[0], calls
    if eligible is None:
        assert not output.exists(), "unknown evidence must not become queue wait/success"
    else:
        assert output.read_text().strip() == f"eligible={eligible}"
        if eligible == "false": assert "WAITING — not verified" in summary.read_text()
    assert "outputs.queue_eligible == 'true'" in JOBS["guardian-preflight"]["if"]
    # বাংলা (governance fix A): সস্তা fatal-gate প্রতিটি PR-এ চলে; ভারী job-গুলো guardian-এর মাধ্যমে Rank-1-এ বাঁধা।
    # বাংলা (#2220): একমাত্র `if` = verified-tree main push-এ skip; PR-এ (WAITING-সহ) সবসময় চলে।
    assert JOBS["fatal-gate"].get("if", "github.event_name != 'push'").startswith("github.event_name != 'push' ||")
    for name in ("fast-gate", "runtime-readiness", "codeql", "edge-gateway-gate", "syntax-and-governance-gate"):
        needs = JOBS[name]["needs"]
        ifs = str(JOBS[name].get("if", ""))
        assert "guardian-preflight" in needs, name
        # বাংলা (recovery deadlock fix): always() থাকলে guardian-preflight+fatal-gate result স্পষ্ট চেক বাধ্যতামূলক
        # (skipped-need propagation এড়াতে always() লাগে, কিন্তু gate-bypass নয়)।
        if "always()" in ifs:
            assert "needs.guardian-preflight.result" in ifs, name
            assert "needs.fatal-gate.result" in ifs, name
            assert "!cancelled()" in ifs, name
    assert "outputs.queue_eligible != 'false'" in JOBS["verify-pr"]["if"]
    assert "needs.verify-pr.result == 'success'" in JOBS["ai-evaluate-and-approve"]["if"]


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
    assert "!cancelled()" in JOBS["verify-pr"]["if"]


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
    # বাংলা (#2220 ধাপ ৪খ): PR coverage = PR-mode dispatch (path filter অসম্ভব) + dispatcher-এর PR event-এ filter নেই
    assert "pull_request" not in triggers and {"pr_number", "pr_head_sha"} <= set(triggers["workflow_dispatch"]["inputs"])
    events = yaml.safe_load((WORKFLOW.parent / "pr-queue-events.yml").read_text())
    pr_trigger = events.get("on", events.get(True))["pull_request"]
    assert "paths" not in pr_trigger and "paths-ignore" not in pr_trigger and "synchronize" in pr_trigger["types"]
    assert triggers["repository_dispatch"]["types"] == ["public-main-push"]


@pytest.mark.parametrize("selected,first,expected", [
    ("supremeai#3", {"mergeStateStatus": "BEHIND"}, [3]),
    ("supremeai#3", {"mergeStateStatus": "CLEAN"}, []),
    ("supremeai-public#3", {"mergeStateStatus": "BEHIND"}, []),
    ("", {"mergeStateStatus": "BEHIND"}, []),
    ("supremeai#3", {"mergeStateStatus": "BEHIND", "mergeable": "CONFLICTING"}, []),
    ("supremeai#3", {"mergeStateStatus": "BEHIND", "isDraft": True}, []),
])
def test_auto_update_real_shell_never_falls_back_to_lower_rank(tmp_path, selected, first, expected):
    """বাংলা: আসল workflow Bash + fake gh; কোনো live API/branch write নয়।"""
    job = JOBS["auto-update-open-prs"]
    step = next(st for st in job["steps"] if st.get("name") == "Update only selected Rank-1 PR branch with latest main")
    script = step["run"]
    bindir = tmp_path / "bin"
    bindir.mkdir()
    calls = tmp_path / "gh.jsonl"
    rows = [{"number": 3, "headRefOid": "a" * 40, "mergeable": "MERGEABLE", "isDraft": False, **first},
            {"number": 4, "headRefOid": "b" * 40, "mergeable": "MERGEABLE", "mergeStateStatus": "BEHIND"}]
    programs = {
        "python3": f"#!{sys.executable}\n" + '''import os, sys
if any(a.endswith("sync_pr_queue_labels.py") for a in sys.argv):
    print(os.environ["SELECTED"])
else:
    os.execv(sys.executable, [sys.executable, *sys.argv[1:]])
''',
        "gh": f"#!{sys.executable}\n" + '''import os, sys, json
args = sys.argv[1:]
with open(os.environ["CALLS"], "a") as f:
    f.write(json.dumps(args) + "\\n")
if args[:2] == ["pr", "list"]:
    print(os.environ["ROWS"])
elif args[:2] == ["pr", "view"]:
    row = next((r for r in json.loads(os.environ["ROWS"]) if str(r["number"]) == args[2]), None)
    if row is None:
        sys.exit(1)
    print(json.dumps({"state": "OPEN", **row}))
elif args[:2] == ["pr", "update-branch"]:
    pass
elif args[:1] == ["api"]:
    print("0")
else:
    sys.exit(2)
''',
        "sleep": "#!/bin/sh\nexit 0\n",
    }
    for name, text in programs.items():
        path = bindir / name
        path.write_text(text)
        path.chmod(0o755)
    env = {**os.environ, "PATH": str(bindir) + os.pathsep + os.environ["PATH"],
           "SELECTED": selected, "ROWS": json.dumps(rows), "CALLS": str(calls),
           "REPO": "Supremeai-bd/supremeai", "GH_TOKEN": "offline-fixture", "MAX_UPDATE": "8"}
    result = subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
    history = [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
    updated = [int(c[2]) for c in history if c[:2] == ["pr", "update-branch"]]
    assert updated == expected
    for call in history:
        if call[:2] == ["pr", "list"]:
            assert call[call.index("--label") + 1] in {"queue:rank-1", "queue:needs-fix", "hold:merge-conflict"}
        # বাংলা (P5): update label sync-এর আগে চলে — শুধু live target PR পড়া হয়; অন্য repo/খালি target-এ কিছুই নয়।
        if call[:2] == ["pr", "view"]:
            assert selected == f"supremeai#{call[2]}"
    if not selected.startswith("supremeai#"):
        assert not any(c[:2] == ["pr", "view"] for c in history)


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
        # বাংলা: workflow এখন shared composite চালায়; তার argv-তেই no-drain বাধ্যতামূলক।
        steps = JOBS["auto-update-open-prs"]["steps"]
        assert any(step.get("uses") == "./.github/actions/sync-pr-queue" for step in steps)
        action = yaml.safe_load((ROOT / ".github/actions/sync-pr-queue/action.yml").read_text())
        assert "args=(--live-queue --consolidate --no-follower-drain)" in action["runs"]["steps"][0]["run"]



def test_stale_base_refresh_lives_in_trusted_main_push_not_pr_context():
    """বাংলা (PR #1476): `pr_base_changed` হলে PR-context-এ update-branch নয় (read-only token-এ চুপচাপ
    ব্যর্থ, আর PAT দিলে PR-context-এ secret) — main push-এর auto-update (PAT) BEHIND rank-1 update করে।"""

    jobs = unified_jobs()
    guard_run = next(s for s in jobs["ai-evaluate-and-approve"]["steps"] if s.get("id") == "guard")["run"]
    assert '"pr_base_changed"' in guard_run and '"update-branch"' not in guard_run
    for name, job in jobs.items():
        for step in job.get("steps") or []:
            code = [ln for ln in str(step.get("run", "")).splitlines() if not ln.strip().startswith("#")]
            if any("update-branch" in ln for ln in code):
                assert "pull_request" not in str(job.get("if", "")), name
    refresh = jobs["auto-update-open-prs"]
    assert "github.event_name == 'push'" in refresh["if"]
    step = next(s for s in refresh["steps"] if "update-branch" in s.get("run", ""))
    assert "SELF_HEAL_PAT" in step["env"]["GH_TOKEN"] and "--next-pr" in step["run"]



def test_waiting_pr_run_is_triage_only():
    """বাংলা (shortest WAITING run): Rank-1 নয় এমন PR-এ শুধু preflight triage (conflict + admin) চলে।
    preflight ছাড়া কোনো root job (needs নেই) PR-এ চলতে পারবে না; আগে WAITING run-এ cleanup×2,
    drift check ও warning summary মিলে ৫টি job চলত — এখন housekeeping/warning/SLE PR-এ মূলত main-only।"""
    gate = "needs.resolve-execution-tier.outputs.queue_eligible == 'true'"
    roots = [name for name, job in JOBS.items() if not job.get("needs")]
    for name in roots:
        cond = " ".join(str(JOBS[name].get("if", "")).split())
        if name == "resolve-execution-tier":
            continue
        assert cond and "pull_request" not in cond, f"{name}: root job WAITING PR run-এ চলতে পারে"
    for name in ("warning-summary",):
        cond = " ".join(str(JOBS[name]["if"]).split())
        # main-only now (PRs already have verification gates); must not run on PRs
        assert "is_pr != 'true'" in cond, name
        assert "resolve-execution-tier" in JOBS[name]["needs"], name
    # বাংলা (#2220 ধাপ ০): drift check reusable workflow-এ queue_eligible input-এ বাঁধা (তার ওপর deploy-config path);
    # cleanup PR-এ আর কখনো নয়। Main-only caller gate also keeps them off PR runs.
    drift = " ".join(str(JOBS["sync-deployment-config-check"]["if"]).split())
    assert "queue_eligible == 'true'" in drift and "deploy_config_changed != 'false'" in drift
    assert "is_pr != 'true'" in drift
    cleanup_if = " ".join(str(JOBS["cleanup-pipeline-logs"]["if"]).split())
    assert "pull_request" not in cleanup_if
    assert "is_pr != 'true'" in cleanup_if
    # বাংলা: main push/nightly-তে preflight-এর ফল নির্বিশেষে cleanup ও drift check চলে
    assert "refs/heads/main" in cleanup_if and "!cancelled()" in cleanup_if
    assert "!cancelled()" in drift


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


def test_main_push_recovers_typed_ci_hold_without_blind_rerun():
    """বাংলা: Rank-1 শূন্য হলেও typed failed-PR recovery চলবে; wrong-run rerun নয়।"""
    steps = JOBS["auto-update-open-prs"]["steps"]
    names = [st.get("name", "") for st in steps]
    script = steps[-1]["run"]
    assert '--recover-stale-ci --repo "${REPO#*/}"' in script
    assert "gh run rerun" not in script
    assert "--label \"queue:needs-fix\"" not in script
    # বাংলা (P5): Rank-1 update এখন আগে আলাদা step-এ; recovery তারও পরে, label sync-এর পরে (শেষ step)।
    update_i = names.index("Update only selected Rank-1 PR branch with latest main")
    sync_i = next(i for i, n in enumerate(names) if n.startswith("Reconcile PR queue"))
    assert update_i < sync_i < len(steps) - 1
    assert "--recover-stale-ci" not in steps[update_i]["run"]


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
    assert tier1 | {"render-heavy-gate-fallback"} <= set(jobs["verify-pr"]["needs"])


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
