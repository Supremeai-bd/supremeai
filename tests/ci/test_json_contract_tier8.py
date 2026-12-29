"""C1 tier-8: --json contracts for schema/timeout/webhook guards."""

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
        cwd=str(ROOT), capture_output=True, text=True, timeout=600)


def test_schema_contract_json():
    proc = _run("schema_contract.py", "--check", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode in (0, 1)
    assert data["ok"] is (proc.returncode == 0)
    assert isinstance(data["required_tables"], list)
    assert isinstance(data["missing_tables"], list)
    proc2 = _run("schema_contract.py", "--check")
    assert proc2.returncode == proc.returncode


def test_timeout_policy_guard_json():
    proc = _run("timeout_policy_guard.py", "--check", "--json")
    data = json.loads(proc.stdout)
    assert data["ok"] is (proc.returncode == 0)
    assert isinstance(data["violations"], list)
    proc2 = _run("timeout_policy_guard.py", "--check")
    assert proc2.returncode == proc.returncode


def test_webhook_signature_checker_json():
    proc = _run("webhook_signature_checker.py", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0  # non-blocking audit mode (documented)
    assert data["count"] == len(data["issues"])
    assert data["ok"] is (data["count"] == 0)
    proc2 = _run("webhook_signature_checker.py")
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
