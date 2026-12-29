"""C1 tier-6: --json contracts for validate/readiness/nightly-red guards."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "ops/ci" / script), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300)


def test_validate_constitution_governance_json():
    proc = _run("validate_constitution_governance.py", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0 and data["ok"] is True and data["errors"] == []
    assert isinstance(data["exemptions_count"], int)
    missing = _run("validate_constitution_governance.py", "--json",
                   "--exceptions", "/nonexistent-governance.yml")
    miss = json.loads(missing.stdout)
    assert missing.returncode == 1 and miss["ok"] is False
    assert "missing" in miss["reason"]
    proc2 = _run("validate_constitution_governance.py")
    assert proc2.returncode == 0 and "is valid" in proc2.stdout


def test_readiness_contract_json():
    proc = _run("readiness_contract.py", "--json")
    data = json.loads(proc.stdout)
    assert data["ok"] is (proc.returncode == 0)
    assert isinstance(data["errors"], list)
    proc2 = _run("readiness_contract.py")
    assert proc2.returncode == proc.returncode
    assert ("[PASS] readiness_contract" in proc2.stdout) is data["ok"]


def test_nightly_red_issue_json_no_report():
    proc = _run("nightly_red_issue.py", "--json", "--report", "/nonexistent-report.json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0  # reporting only; never changes gate verdict
    assert data["action"] == "no_report" and data["repo"]
    proc2 = _run("nightly_red_issue.py", "--report", "/nonexistent-report.json")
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
