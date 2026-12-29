"""C1 tier-9: --json contracts for secret-hygiene/sle-ledger/rls guards."""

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


def test_secret_hygiene_guard_json():
    proc = _run("secret_hygiene_guard.py", "--self-test", "--json")
    assert proc.returncode == 0 and json.loads(proc.stdout) == {"self_test_ok": True}
    help_proc = _run("secret_hygiene_guard.py", "--json")
    help_data = json.loads(help_proc.stdout)
    assert help_proc.returncode == 0 and help_data["mode"] == "help"
    check = _run("secret_hygiene_guard.py", "--check", "--json")
    data = json.loads(check.stdout)
    assert check.returncode == 0 and data["ok"] is True  # report-only without --strict
    for key in ("test_secret_isolation", "single_file_secrets", "vite_keys", "undocumented"):
        assert isinstance(data[key], list)
    text = _run("secret_hygiene_guard.py", "--self-test")
    assert text.returncode == 0 and "self-test: PASS" in text.stdout


def test_sle_ledger_json_flag(tmp_path):
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps({"jobs": []}), encoding="utf-8")
    proc = _run("sle_ledger.py", "--jobs-json", str(jobs), "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0 and data["job_count"] == 0
    proc2 = _run("sle_ledger.py", "--jobs-json", str(jobs))
    assert proc2.returncode == 0 and json.loads(proc2.stdout) == data


def test_rls_rbac_auditor_json():
    proc = _run("rls_rbac_auditor.py", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0  # advisory by default
    assert data["total"] == len(data["sql_findings"]) + len(data["rbac_findings"])
    assert data["ok"] is (data["total"] == 0)
    strict = _run("rls_rbac_auditor.py", "--json", "--fail-on-findings")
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
