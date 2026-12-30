"""Consolidated --json contract tests (shrink Batch 2).

Mechanical merge of test_json_contract_tier2..10 + test_json_contract_gaps:
every original test body/assertion preserved; private helpers renamed
per source file; cross-file imports (tier2 ROOT/_run) resolved locally.
Collected-case parity vs originals verified (153 with relocations).
"""

from __future__ import annotations
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "ops" / "ci"))
import importlib.util
import json
import subprocess
import os
import importlib
import pytest
import types
import pr_ci_runs as runs  # noqa: E402


# --- tests/ci/test_json_contract_tier2.py ---

def _tier2__run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "ops/ci" / script), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300)

def test_workflow_job_name_guard_check_json():
    proc = _tier2__run("workflow_job_name_guard.py", "--check", "--json")
    data = json.loads(proc.stdout)
    assert data["ok"] is True and data["count"] == 0 and data["violations"] == []
    assert proc.returncode == 0
    # default text mode unchanged
    proc2 = _tier2__run("workflow_job_name_guard.py", "--check")
    assert proc2.returncode == 0 and "OK: all workflow jobs declare a name" in proc2.stdout

def test_workflow_job_name_guard_self_test_json():
    proc = _tier2__run("workflow_job_name_guard.py", "--self-test", "--json")
    assert proc.returncode == 0
    assert json.loads(proc.stdout) == {"self_test_ok": True}

def test_secret_graph_regen_check_json():
    proc = _tier2__run("secret_graph_regen.py", "--check", "--json")
    data = json.loads(proc.stdout)
    # real tree: either skipped (no audit file in this checkout) or synced/drift report
    assert proc.returncode in (0, 1)
    assert ("skipped" in data) or ("ok" in data)
    if "ok" in data:
        assert proc.returncode == (0 if data["ok"] or not data.get("strict") else 1) or data["ok"]

def test_mirror_drift_guard_json():
    proc = _tier2__run("mirror_drift_guard.py", "--json")
    data = json.loads(proc.stdout)
    assert isinstance(data["pairs"], list) and isinstance(data["problems"], list)
    assert data["ok"] == (not data["problems"])
    assert proc.returncode == 0  # report-only without --strict
    proc2 = _tier2__run("mirror_drift_guard.py", "--strict", "--json")
    data2 = json.loads(proc2.stdout)
    assert proc2.returncode == (1 if data2["problems"] else 0)

def test_labs_register_and_run_new_guards():
    spec = importlib.util.spec_from_file_location(
        "labs_tier2_under_test", ROOT / "ops/ci/verification_labs.py")
    labs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = labs
    spec.loader.exec_module(labs)
    names = [lab[0] for lab in labs.LABS]
    for expected in ("workflow_job_name_guard", "secret_graph_regen", "mirror_drift_guard"):
        assert expected in names
    entry = next(lab for lab in labs.LABS if lab[0] == "workflow_job_name_guard")
    result = labs.run_lab(ROOT, *entry)
    assert result["status"] == "pass" and result["json_contract"] is True

# --- tests/ci/test_json_contract_tier3.py ---

def _tier3__run(script: str, *args: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(ROOT / "ops/ci" / script), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300, env=env)

def test_battery_status_summary_json_missing_file(tmp_path):
    proc = _tier3__run("battery_status_summary.py", "--json", str(tmp_path / "nope.json"))
    data = json.loads(proc.stdout)
    assert proc.returncode == 0  # diagnostic, never a gate (documented contract)
    assert data["exists"] is False and data["status"] is None
    assert data["error"] and data["lines"] == [data["error"]]

def test_battery_status_summary_json_with_status_file(tmp_path):
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps(
        {"outcome": "clean", "pytest_exit": 0, "elapsed_seconds": 12.5,
         "halted_by": None, "where": None}), encoding="utf-8")
    proc = _tier3__run("battery_status_summary.py", str(status_file), "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0 and data["exists"] is True
    assert data["status"]["outcome"] == "clean" and data["error"] is None
    assert any("outcome=clean" in line for line in data["lines"])
    # default text mode unchanged
    proc2 = _tier3__run("battery_status_summary.py", str(status_file))
    assert proc2.returncode == 0 and "budget-guard status:" in proc2.stdout

def test_check_gateway_context_json():
    proc = _tier3__run("check_gateway_context.py", "--json")
    data = json.loads(proc.stdout)
    assert data["total_sites"] >= 1 and isinstance(data["violations"], list)
    assert data["ok"] == (not data["violations"]) and "baseline" in data
    assert proc.returncode == 0
    proc2 = _tier3__run("check_gateway_context.py")
    assert proc2.returncode == 0 and "[gateway-context] PASS" in proc2.stdout

def test_brain_shadow_report_json_missing_env():
    env = {k: v for k, v in os.environ.items()
           if k not in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY")}
    proc = subprocess.run(
        [sys.executable, str(ROOT / "ops/ci/brain_shadow_report.py"), "--json"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120, env=env)
    data = json.loads(proc.stdout)
    assert data["ok"] is False and "SUPABASE_URL" in data["error"]
    assert proc.returncode == 1  # same exit as uncaught SystemExit before

def test_active_slot_status_json_dry_run():
    proc = _tier3__run("active_slot_status.py", "--dry-run", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0 and data["dry_run"] is True
    assert [s["role"] for s in data["slots"]] == [
        "API / Gateway", "Worker", "MCP Tower", "Tiny AI Brain"]
    assert data["slots"][0]["slot_a"] == {"key": "api_blue", "status": "dry-run"}
    assert data["slots"][-1]["slot_b"] is None  # dedicated brain slot
    assert data["markdown"].startswith("### 🔀 Active Backend Slot Status")
    # default markdown path unchanged (step-summary consumers)
    proc2 = _tier3__run("active_slot_status.py", "--dry-run")
    assert proc2.returncode == 0
    assert "| Backend Role | Active Slot | Blue (Slot A) | Green (Slot B) |" in proc2.stdout
    assert proc2.stdout == data["markdown"] + "\n\n" or proc2.stdout.strip() == data["markdown"].strip()

def test_labs_register_new_scripts():
    spec = importlib.util.spec_from_file_location(
        "labs_tier3_under_test", ROOT / "ops/ci/verification_labs.py")
    labs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = labs
    spec.loader.exec_module(labs)
    names = [lab[0] for lab in labs.LABS]
    for expected in ("battery_status_summary", "check_gateway_context",
                     "active_slot_status", "brain_shadow_report"):
        assert expected in names
    entry = next(lab for lab in labs.LABS if lab[0] == "battery_status_summary")
    result = labs.run_lab(ROOT, *entry)
    assert result["status"] == "pass" and result["json_contract"] is True
    brain = next(lab for lab in labs.LABS if lab[0] == "brain_shadow_report")
    assert labs.run_lab(ROOT, *brain)["status"] == "pass"  # scan mode, no env needed

# --- tests/ci/test_json_contract_tier4.py ---

def _tier4__run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "ops/ci" / script), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300)

def _tier4__load_catalog_module():
    spec = importlib.util.spec_from_file_location(
        "catalog_gen_under_test", ROOT / "ops/ci/generate_agent_catalog.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod

def test_catalog_detects_manual_json_patterns():
    """`\"--json\" in args/sys.argv` প্যাটার্নও supports_json হিসেবে গোনা হয়।"""
    gen = _tier4__load_catalog_module()
    for rel in ("ops/ci/battery_status_summary.py",
                "ops/ci/check_gateway_context.py",
                "ops/ci/check_database_schema.py"):
        entry = gen.parse_ops_cli(ROOT / rel)
        assert entry["has_main"] is True
        assert entry["supports_json"] is True, rel

def test_database_schema_self_test_json():
    proc = _tier4__run("check_database_schema.py", "--self-test", "--json")
    assert proc.returncode == 0
    assert json.loads(proc.stdout) == {"self_test_ok": True}
    proc2 = _tier4__run("check_database_schema.py", "--self-test")
    assert proc2.returncode == 0 and "SELF-TEST PASS" in proc2.stdout

@pytest.mark.skipif(importlib.util.find_spec("loguru") is None,
                    reason="coverage_quality_gate needs loguru (requirements-dev)")
def test_coverage_gate_json_pass_fail_and_missing_tier(tmp_path):
    policy = tmp_path / "policy.yaml"
    policy.write_text(
        "thresholds:\n  overall:\n    pr: 10\n  critical:\n    pr: 10\n"
        "critical:\n  - \"core/**\"\n", encoding="utf-8")

    def cov(covered: int) -> Path:
        data = {"files": {"core/x.py": {"summary": {"num_statements": 10,
                                                    "covered_lines": covered}}},
                "totals": {"percent_covered": covered * 10.0}}
        path = tmp_path / f"cov{covered}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    ok_proc = _tier4__run("coverage_quality_gate.py", str(cov(9)), str(policy),
                   "--tiers", "overall,critical", "--json")
    data = json.loads(ok_proc.stdout)
    assert ok_proc.returncode == 0 and data["ok"] is True
    tiers = {t["tier"]: t for t in data["tiers"]}
    assert tiers["overall"]["passed"] is True
    assert tiers["critical"]["coverage_pct"] == 90.0 and tiers["critical"]["passed"] is True

    bad_proc = _tier4__run("coverage_quality_gate.py", str(cov(0)), str(policy),
                    "--tiers", "overall,critical", "--json")
    bad = json.loads(bad_proc.stdout)
    assert bad_proc.returncode == 1 and bad["ok"] is False
    bad_tiers = {t["tier"]: t for t in bad["tiers"]}
    assert bad_tiers["critical"]["passed"] is False
    assert bad_tiers["critical"]["coverage_pct"] == 0.0

    missing = _tier4__run("coverage_quality_gate.py", str(cov(9)), str(policy), "--json")
    miss = json.loads(missing.stdout)
    assert missing.returncode == 2 and miss["ok"] is False and "glob" in miss["reason"]

    text = _tier4__run("coverage_quality_gate.py", str(cov(9)), str(policy),
                "--tiers", "overall,critical")
    assert text.returncode == 0 and "PASSED" in text.stdout + text.stderr

def test_labs_register_tier4_and_run_new_ones():
    spec = importlib.util.spec_from_file_location(
        "labs_tier4_under_test", ROOT / "ops/ci/verification_labs.py")
    labs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = labs
    spec.loader.exec_module(labs)
    names = [lab[0] for lab in labs.LABS]
    for expected in ("check_database_schema", "coverage_quality_gate",
                     "connections_check", "measure_autofix_acceptance"):
        assert expected in names
    for lab_name in ("connections_check", "check_database_schema"):
        entry = next(lab for lab in labs.LABS if lab[0] == lab_name)
        result = labs.run_lab(ROOT, *entry)
        assert result["status"] == "pass", lab_name

# --- tests/ci/test_json_contract_tier5.py ---

def test_advisory_fast_preflight_json():
    proc = _tier2__run("advisory_fast_preflight.py", "--json", "--changed-since", "HEAD")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0
    assert data["phase"] == "6-advisory-fast-preflight"
    assert data["outcome"] in ("no-tests-selected", "pass", "fail", "budget-exceeded")
    assert isinstance(data["selected_tests"], list)
    proc2 = _tier2__run("advisory_fast_preflight.py", "--changed-since", "HEAD")
    assert proc2.returncode == 0 and "advisory preflight:" in proc2.stdout

def test_bisect_lesson_feed_json_noop_and_self_test():
    proc = _tier2__run("bisect_lesson_feed.py", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0 and data["fed"] is False
    assert data["reason"] == "no --report given"
    proc2 = _tier2__run("bisect_lesson_feed.py", "--self-test", "--json")
    assert proc2.returncode == 0 and json.loads(proc2.stdout) == {"self_test_ok": True}
    proc3 = _tier2__run("bisect_lesson_feed.py", "--report", "/nonexistent/report.json", "--json")
    data3 = json.loads(proc3.stdout)
    assert proc3.returncode == 0 and data3["reason"] == "report not found"
    proc4 = _tier2__run("bisect_lesson_feed.py")
    assert proc4.returncode == 0 and "honest no-op" in proc4.stdout

def test_docs_garbage_tree_sweep_json_check_and_list():
    proc = _tier2__run("docs_garbage_tree_sweep.py", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode in (0, 2)
    assert data["ok"] is (proc.returncode == 0)
    assert isinstance(data["new_offenders"], list) and "grandfathered" in data
    proc2 = _tier2__run("docs_garbage_tree_sweep.py", "--list", "--json")
    data2 = json.loads(proc2.stdout)
    assert proc2.returncode == 0 and data2["mode"] == "list"
    assert data2["count"] == len(data2["offenders"])

def test_docs_garbage_regen_json_in_tmp(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location(
        "garbage_under_test", ROOT / "ops/ci/docs_garbage_tree_sweep.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    mod.BASELINE_PATH = tmp_path / "baseline.txt"
    rc = mod.main(["--regen", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["regenerated"] is True
    assert mod.BASELINE_PATH.is_file()

def test_labs_register_tier5_and_run():
    spec = importlib.util.spec_from_file_location(
        "labs_tier5_under_test", ROOT / "ops/ci/verification_labs.py")
    labs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = labs
    spec.loader.exec_module(labs)
    names = [lab[0] for lab in labs.LABS]
    for expected in ("advisory_fast_preflight", "bisect_lesson_feed", "docs_garbage_tree_sweep"):
        assert expected in names
    for lab_name in ("bisect_lesson_feed", "docs_garbage_tree_sweep"):
        entry = next(lab for lab in labs.LABS if lab[0] == lab_name)
        result = labs.run_lab(ROOT, *entry)
        assert result["status"] == "pass" and result["json_contract"] is True, lab_name

# --- tests/ci/test_json_contract_tier6.py ---

def test_validate_constitution_governance_json():
    proc = _tier2__run("validate_constitution_governance.py", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0 and data["ok"] is True and data["errors"] == []
    assert isinstance(data["exemptions_count"], int)
    missing = _tier2__run("validate_constitution_governance.py", "--json",
                   "--exceptions", "/nonexistent-governance.yml")
    miss = json.loads(missing.stdout)
    assert missing.returncode == 1 and miss["ok"] is False
    assert "missing" in miss["reason"]
    proc2 = _tier2__run("validate_constitution_governance.py")
    assert proc2.returncode == 0 and "is valid" in proc2.stdout

def test_readiness_contract_json():
    proc = _tier2__run("readiness_contract.py", "--json")
    data = json.loads(proc.stdout)
    assert data["ok"] is (proc.returncode == 0)
    assert isinstance(data["errors"], list)
    proc2 = _tier2__run("readiness_contract.py")
    assert proc2.returncode == proc.returncode
    assert ("[PASS] readiness_contract" in proc2.stdout) is data["ok"]

def test_nightly_red_issue_json_no_report():
    proc = _tier2__run("nightly_red_issue.py", "--json", "--report", "/nonexistent-report.json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0  # reporting only; never changes gate verdict
    assert data["action"] == "no_report" and data["repo"]
    proc2 = _tier2__run("nightly_red_issue.py", "--report", "/nonexistent-report.json")
    assert proc2.returncode == 0 and "nightly red issue: no_report" in proc2.stdout

def test_labs_register_tier6_and_run():
    spec = importlib.util.spec_from_file_location(
        "labs_tier6_under_test", ROOT / "ops/ci/verification_labs.py")
    labs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = labs
    spec.loader.exec_module(labs)
    names = [lab[0] for lab in labs.LABS]
    for expected in ("validate_constitution_governance", "readiness_contract", "nightly_red_issue"):
        assert expected in names
    for lab_name in ("readiness_contract", "nightly_red_issue"):
        entry = next(lab for lab in labs.LABS if lab[0] == lab_name)
        result = labs.run_lab(ROOT, *entry)
        assert result["status"] == "pass" and result["json_contract"] is True, lab_name

# --- tests/ci/test_json_contract_tier7.py ---

def test_semgrep_guard_json(tmp_path):
    probe = tmp_path / "clean_probe.py"
    probe.write_text("x = 1\n", encoding="utf-8")
    proc = _tier2__run("semgrep_guard.py", "--files", str(probe), "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode in (0, 1)
    assert data["files_scanned"] == 1 and isinstance(data["errors"], list)
    assert data["ok"] is (proc.returncode == 0)
    proc2 = _tier2__run("semgrep_guard.py", "--files", str(probe))
    assert proc2.returncode == proc.returncode

def test_silent_failure_guard_json():
    proc = _tier2__run("silent_failure_guard.py", "--check", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode in (0, 1)
    assert data["ok"] is (proc.returncode == 0)
    if not data["ok"]:
        assert data["stage"] in ("workflows", "empty_excepts")
    proc2 = _tier2__run("silent_failure_guard.py", "--check")
    assert proc2.returncode == proc.returncode

def test_public_surface_guard_json():
    proc = _tier2__run("public_surface_guard.py", "--check", "--json")
    data = json.loads(proc.stdout)
    assert data["ok"] is (proc.returncode == 0)
    assert isinstance(data["errors"], list)
    proc2 = _tier2__run("public_surface_guard.py", "--check")
    assert proc2.returncode == proc.returncode
    assert ("[PASS] public_surface_guard" in proc2.stdout) is data["ok"]

# --- tests/ci/test_json_contract_tier8.py ---

def test_schema_contract_json():
    proc = _tier2__run("schema_contract.py", "--check", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode in (0, 1)
    assert data["ok"] is (proc.returncode == 0)
    assert isinstance(data["required_tables"], list)
    assert isinstance(data["missing_tables"], list)
    proc2 = _tier2__run("schema_contract.py", "--check")
    assert proc2.returncode == proc.returncode

def test_timeout_policy_guard_json():
    proc = _tier2__run("timeout_policy_guard.py", "--check", "--json")
    data = json.loads(proc.stdout)
    assert data["ok"] is (proc.returncode == 0)
    assert isinstance(data["violations"], list)
    proc2 = _tier2__run("timeout_policy_guard.py", "--check")
    assert proc2.returncode == proc.returncode

def test_webhook_signature_checker_json():
    proc = _tier2__run("webhook_signature_checker.py", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0  # non-blocking audit mode (documented)
    assert data["count"] == len(data["issues"])
    assert data["ok"] is (data["count"] == 0)
    proc2 = _tier2__run("webhook_signature_checker.py")
    assert proc2.returncode == 0 and "Auditing Webhook" in proc2.stdout

def test_labs_register_tier8_and_run():
    spec = importlib.util.spec_from_file_location(
        "labs_tier8_under_test", ROOT / "ops/ci/verification_labs.py")
    labs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = labs
    spec.loader.exec_module(labs)
    names = [lab[0] for lab in labs.LABS]
    for expected in ("schema_contract", "timeout_policy_guard", "webhook_signature_checker"):
        assert expected in names
    entry = next(lab for lab in labs.LABS if lab[0] == "webhook_signature_checker")
    result = labs.run_lab(ROOT, *entry)
    assert result["status"] == "pass" and result["json_contract"] is True

# --- tests/ci/test_json_contract_tier9.py ---

def test_secret_hygiene_guard_json():
    proc = _tier2__run("secret_hygiene_guard.py", "--self-test", "--json")
    assert proc.returncode == 0 and json.loads(proc.stdout) == {"self_test_ok": True}
    help_proc = _tier2__run("secret_hygiene_guard.py", "--json")
    help_data = json.loads(help_proc.stdout)
    assert help_proc.returncode == 0 and help_data["mode"] == "help"
    check = _tier2__run("secret_hygiene_guard.py", "--check", "--json")
    data = json.loads(check.stdout)
    assert check.returncode == 0 and data["ok"] is True  # report-only without --strict
    for key in ("test_secret_isolation", "single_file_secrets", "vite_keys", "undocumented"):
        assert isinstance(data[key], list)
    text = _tier2__run("secret_hygiene_guard.py", "--self-test")
    assert text.returncode == 0 and "self-test: PASS" in text.stdout

def test_sle_ledger_json_flag(tmp_path):
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps({"jobs": []}), encoding="utf-8")
    proc = _tier2__run("sle_ledger.py", "--jobs-json", str(jobs), "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0 and data["job_count"] == 0
    proc2 = _tier2__run("sle_ledger.py", "--jobs-json", str(jobs))
    assert proc2.returncode == 0 and json.loads(proc2.stdout) == data

def test_rls_rbac_auditor_json():
    proc = _tier2__run("rls_rbac_auditor.py", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0  # advisory by default
    assert data["total"] == len(data["sql_findings"]) + len(data["rbac_findings"])
    assert data["ok"] is (data["total"] == 0)
    strict = _tier2__run("rls_rbac_auditor.py", "--json", "--fail-on-findings")
    strict_data = json.loads(strict.stdout)
    assert strict.returncode == (1 if strict_data["total"] else 0)

def test_labs_register_tier9_and_run_rls():
    spec = importlib.util.spec_from_file_location(
        "labs_tier9_under_test", ROOT / "ops/ci/verification_labs.py")
    labs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = labs
    spec.loader.exec_module(labs)
    names = [lab[0] for lab in labs.LABS]
    for expected in ("secret_hygiene_guard", "sle_ledger", "rls_rbac_auditor"):
        assert expected in names
    entry = next(lab for lab in labs.LABS if lab[0] == "rls_rbac_auditor")
    result = labs.run_lab(ROOT, *entry)
    assert result["status"] == "pass" and result["json_contract"] is True

# --- tests/ci/test_json_contract_tier10.py ---

def test_rate_limit_endpoint_checker_json():
    proc = _tier2__run("rate_limit_endpoint_checker.py", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0  # audit mode (documented)
    assert data["count"] == len(data["issues"])
    assert data["ok"] is (data["count"] == 0)
    assert isinstance(data["protected_paths_count"], int)
    proc2 = _tier2__run("rate_limit_endpoint_checker.py")
    assert proc2.returncode == 0 and "Auditing sensitive endpoints" in proc2.stdout

def test_guard_inventory_json_check_and_list():
    proc = _tier2__run("guard_inventory.py", "--check", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode in (0, 1)
    assert data["mode"] == "check" and data["ok"] is (proc.returncode == 0)
    assert isinstance(data["new"], list) and isinstance(data["fixed"], list)
    listed = _tier2__run("guard_inventory.py", "--list", "--json")
    list_data = json.loads(listed.stdout)
    assert listed.returncode == 0 and list_data["mode"] == "list"
    assert list_data["wired_count"] == len(list_data["wired"])

def test_guard_inventory_baseline_json_tmp(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location(
        "guard_inv_under_test", ROOT / "ops/ci/guard_inventory.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    mod.REGISTER = tmp_path / "register.json"
    rc = mod.main(["--baseline", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["mode"] == "baseline" and data["written"] is True
    assert mod.REGISTER.is_file()

def test_tracker_freshness_json_flag():
    proc = _tier2__run("tracker_freshness.py", "--tracker", "docs/runbooks/blockers.md",
                "--dry-run", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0
    assert data["tracker"] == "docs/runbooks/blockers.md" and data["issues"] == []

def test_labs_register_tier10_and_run():
    spec = importlib.util.spec_from_file_location(
        "labs_tier10_under_test", ROOT / "ops/ci/verification_labs.py")
    labs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = labs
    spec.loader.exec_module(labs)
    names = [lab[0] for lab in labs.LABS]
    for expected in ("rate_limit_endpoint_checker", "guard_inventory", "tracker_freshness"):
        assert expected in names
    for lab_name in ("rate_limit_endpoint_checker", "guard_inventory"):
        entry = next(lab for lab in labs.LABS if lab[0] == lab_name)
        result = labs.run_lab(ROOT, *entry)
        assert result["status"] == "pass" and result["json_contract"] is True, lab_name

# --- tests/ci/test_json_contract_gaps.py ---

def _gaps__run_guard(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "ops/ci/module_layout_guard.py"), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300)

def test_module_layout_report_json():
    proc = _gaps__run_guard("--report", "--json")
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert {"production_files", "flat_core_modules", "duplicate_basenames"} <= set(data)

def test_module_layout_check_json():
    proc = _gaps__run_guard("--check", "--json")
    data = json.loads(proc.stdout)  # stdout pure JSON
    assert data["mode"] == "check" and isinstance(data["problems"], list)
    assert {"flat", "duplicate", "sys_path", "production_files"} <= set(data["counts"])
    # exit code ও ok মেলে
    assert (proc.returncode == 0) == data["ok"]

def test_module_layout_self_test_json():
    proc = _gaps__run_guard("--self-test", "--json")
    assert proc.returncode == 0
    assert json.loads(proc.stdout) == {"self_test_ok": True}
    # human OK লাইন stdout-এ নেই (stderr-এ গেছে)
    assert "self-test: OK" in proc.stderr

def test_verification_labs_scan_now_passes_both():
    spec = importlib.util.spec_from_file_location(
        "labs_for_json_gap_test", ROOT / "ops/ci/verification_labs.py")
    labs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = labs
    spec.loader.exec_module(labs)
    assert labs._scan_json_support(ROOT / "ops/ci/module_layout_guard.py") is True
    assert labs._scan_json_support(ROOT / "ops/ci/pr_ci_runs.py") is True

def test_pr_ci_runs_json_contract(monkeypatch, capsys):
    fake_transport = types.ModuleType("gh_transport")
    fake_transport.owner_api = lambda *a, **k: None
    monkeypatch.setitem(sys.modules, "gh_transport", fake_transport)
    monkeypatch.setattr(runs, "dispatch_after_update",
                        lambda repo, pr, old_head, api=None, sleep=None: "dispatched")
    rc = runs.main(["--repo", "o/r", "--after-update", "7",
                    "--old-head", "abc123", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data == {"repo": "o/r", "pr": 7, "old_head": "abc123", "result": "dispatched"}
    # legacy text mode unchanged
    assert runs.main(["--repo", "o/r", "--after-update", "7", "--old-head", "abc123"]) == 0
    assert "PR #7 after update: dispatched" in capsys.readouterr().out


# --- Shrink Batch 3a (B1): --json contracts for read-only backlog guards ---

def _b1__run(script, *args, env_extra=None, input_text=None):
    env = {k: v for k, v in os.environ.items() if k not in {
        "GH_TOKEN", "GH_REPO", "SUPREMEAI_API_URL", "CUSTOMER_TOKEN",
        "ADMIN_ENDPOINT_TOKEN", "GITHUB_OUTPUT"}}
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(ROOT / "ops/ci" / script), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300,
        env=env, input=input_text)


def test_b1_resolve_execution_tier_json():
    proc = _b1__run("resolve_execution_tier.py", "--json")
    payload = json.loads(proc.stdout)
    assert proc.returncode == 0
    assert payload["ok"] is True
    assert payload["tier"] in {"local-self-hosted", "render-ci-runner", "github-ubuntu-render-backend", "github-ubuntu-emergency"}
    plain = _b1__run("resolve_execution_tier.py")
    assert plain.returncode == 0
    assert plain.stdout.startswith("SELECTED_EXECUTION_TIER=")


def test_b1_tenant_negative_battery_misconfigured_json():
    proc = _b1__run("tenant_negative_battery.py", "--json")
    payload = json.loads(proc.stdout)
    assert proc.returncode == 2
    assert payload["ok"] is False
    assert "misconfigured" in payload["reason"]
    plain = _b1__run("tenant_negative_battery.py")
    assert plain.returncode == 2
    assert "misconfigured" in plain.stdout


def test_b1_manifest_parity_self_test_json():
    proc = _b1__run("manifest_parity_guard.py", "--self-test", "--json")
    payload = json.loads(proc.stdout)
    assert proc.returncode == 0
    assert payload == {"ok": True, "mode": "self-test", "failures": []}


def test_b1_manifest_parity_check_json_schema():
    proc = _b1__run("manifest_parity_guard.py", "--check", "--json")
    payload = json.loads(proc.stdout)
    assert payload["mode"] == "check"
    assert payload["ok"] == (proc.returncode == 0)
    for key in ("total", "missing_from_lock", "version_conflicts", "downgrades", "undeclared_imports"):
        assert key in payload


def test_b1_openapi_self_test_json():
    proc = _b1__run("openapi_spec_parity_guard.py", "--self-test", "--json")
    payload = json.loads(proc.stdout)
    assert proc.returncode == 0
    assert payload["ok"] is True


def test_b1_openapi_check_json_schema():
    proc = _b1__run("openapi_spec_parity_guard.py", "--check", "--json")
    payload = json.loads(proc.stdout)
    assert payload["mode"] == "check"
    assert payload["ok"] == (proc.returncode == 0)
    assert "spec_operations" in payload


def test_b1_owner_action_self_test_json():
    proc = _b1__run("owner_action_queue_guard.py", "--self-test", "--json")
    payload = json.loads(proc.stdout)
    assert proc.returncode == 0
    assert payload["ok"] is True
    assert len(payload["checks"]) == 5


def test_b1_owner_action_stdin_json():
    import owner_action_queue_guard as oqg

    bad = _b1__run("owner_action_queue_guard.py", "--stdin", "--json",
                   input_text=oqg.SELF_TEST_BODIES["no_marker"])
    payload = json.loads(bad.stdout)
    assert bad.returncode == 1
    assert payload["ok"] is False
    assert payload["problems"]
    good = _b1__run("owner_action_queue_guard.py", "--stdin", "--json",
                    input_text=oqg.SELF_TEST_BODIES["clean"])
    payload2 = json.loads(good.stdout)
    assert good.returncode == 0
    assert payload2["ok"] is True


def test_b1_workflow_validity_self_test_json():
    proc = _b1__run("workflow_validity_guard.py", "--self-test", "--json")
    payload = json.loads(proc.stdout)
    assert proc.returncode == 0
    assert payload["ok"] is True
    assert payload["passed"] == payload["total"]


def test_b1_workflow_validity_check_json():
    proc = _b1__run("workflow_validity_guard.py", "--check", "--json")
    payload = json.loads(proc.stdout)
    assert proc.returncode == 0
    assert payload["ok"] is True
    assert payload["files"] >= 30
    assert payload["problems"] == []


def test_b1_schedule_watchdog_missing_token_json():
    proc = _b1__run("schedule_watchdog.py", "--json")
    payload = json.loads(proc.stdout)
    assert proc.returncode == 2
    assert payload["ok"] is False
    assert "GH_TOKEN" in payload["reason"]
