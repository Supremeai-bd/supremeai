"""C1 tier-2: nightly guard scripts' --json contracts + labs registration."""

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


def test_workflow_job_name_guard_check_json():
    proc = _run("workflow_job_name_guard.py", "--check", "--json")
    data = json.loads(proc.stdout)
    assert data["ok"] is True and data["count"] == 0 and data["violations"] == []
    assert proc.returncode == 0
    # default text mode unchanged
    proc2 = _run("workflow_job_name_guard.py", "--check")
    assert proc2.returncode == 0 and "OK: all workflow jobs declare a name" in proc2.stdout


def test_workflow_job_name_guard_self_test_json():
    proc = _run("workflow_job_name_guard.py", "--self-test", "--json")
    assert proc.returncode == 0
    assert json.loads(proc.stdout) == {"self_test_ok": True}


def test_secret_graph_regen_check_json():
    proc = _run("secret_graph_regen.py", "--check", "--json")
    data = json.loads(proc.stdout)
    # real tree: either skipped (no audit file in this checkout) or synced/drift report
    assert proc.returncode in (0, 1)
    assert ("skipped" in data) or ("ok" in data)
    if "ok" in data:
        assert proc.returncode == (0 if data["ok"] or not data.get("strict") else 1) or data["ok"]


def test_mirror_drift_guard_json():
    proc = _run("mirror_drift_guard.py", "--json")
    data = json.loads(proc.stdout)
    assert isinstance(data["pairs"], list) and isinstance(data["problems"], list)
    assert data["ok"] == (not data["problems"])
    assert proc.returncode == 0  # report-only without --strict
    proc2 = _run("mirror_drift_guard.py", "--strict", "--json")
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
