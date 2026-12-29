"""C1 tier-4 + catalog detection: manual --json patterns are recognized."""

from __future__ import annotations

import importlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "ops/ci" / script), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300)


def _load_catalog_module():
    spec = importlib.util.spec_from_file_location(
        "catalog_gen_under_test", ROOT / "ops/ci/generate_agent_catalog.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_catalog_detects_manual_json_patterns():
    """`\"--json\" in args/sys.argv` প্যাটার্নও supports_json হিসেবে গোনা হয়।"""
    gen = _load_catalog_module()
    for rel in ("ops/ci/battery_status_summary.py",
                "ops/ci/check_gateway_context.py",
                "ops/ci/check_database_schema.py"):
        entry = gen.parse_ops_cli(ROOT / rel)
        assert entry["has_main"] is True
        assert entry["supports_json"] is True, rel


def test_database_schema_self_test_json():
    proc = _run("check_database_schema.py", "--self-test", "--json")
    assert proc.returncode == 0
    assert json.loads(proc.stdout) == {"self_test_ok": True}
    proc2 = _run("check_database_schema.py", "--self-test")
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

    ok_proc = _run("coverage_quality_gate.py", str(cov(9)), str(policy),
                   "--tiers", "overall,critical", "--json")
    data = json.loads(ok_proc.stdout)
    assert ok_proc.returncode == 0 and data["ok"] is True
    tiers = {t["tier"]: t for t in data["tiers"]}
    assert tiers["overall"]["passed"] is True
    assert tiers["critical"]["coverage_pct"] == 90.0 and tiers["critical"]["passed"] is True

    bad_proc = _run("coverage_quality_gate.py", str(cov(0)), str(policy),
                    "--tiers", "overall,critical", "--json")
    bad = json.loads(bad_proc.stdout)
    assert bad_proc.returncode == 1 and bad["ok"] is False
    bad_tiers = {t["tier"]: t for t in bad["tiers"]}
    assert bad_tiers["critical"]["passed"] is False
    assert bad_tiers["critical"]["coverage_pct"] == 0.0

    missing = _run("coverage_quality_gate.py", str(cov(9)), str(policy), "--json")
    miss = json.loads(missing.stdout)
    assert missing.returncode == 2 and miss["ok"] is False and "glob" in miss["reason"]

    text = _run("coverage_quality_gate.py", str(cov(9)), str(policy),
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
