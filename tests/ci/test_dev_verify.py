"""dev_verify — one-command local health gate (ops/ci/dev_verify.py)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "ops/ci/dev_verify.py"), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600)


def test_dev_verify_skip_labs_json_contract():
    proc = _run("--skip-labs", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0
    names = [c["name"] for c in data["checks"]]
    assert names == ["agent_catalog", "detector_measurement",
                     "connections_board", "verification_labs"]
    by_name = {c["name"]: c for c in data["checks"]}
    assert by_name["agent_catalog"]["status"] == "pass"
    assert by_name["detector_measurement"]["status"] == "pass"
    assert "15/15" in by_name["detector_measurement"]["detail"]
    assert by_name["verification_labs"]["status"] == "skip"
    assert data["summary"]["fail"] == 0 and data["summary"]["total"] == 4


def test_dev_verify_text_mode():
    proc = _run("--skip-labs")
    assert proc.returncode == 0
    assert "[pass] agent_catalog" in proc.stdout
    assert proc.stdout.rstrip().endswith("skip=1")


def test_check_labs_skip_row_pure():
    spec = importlib.util.spec_from_file_location(
        "dev_verify_under_test", ROOT / "ops/ci/dev_verify.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    row = mod.check_labs(skip=True, timeout=10)
    assert row == {"name": "verification_labs", "status": "skip", "detail": "--skip-labs"}
