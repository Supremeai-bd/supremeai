"""C1 tier-10: --json contracts for rate-limit/guard-inventory/tracker guards."""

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


def test_rate_limit_endpoint_checker_json():
    proc = _run("rate_limit_endpoint_checker.py", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0  # audit mode (documented)
    assert data["count"] == len(data["issues"])
    assert data["ok"] is (data["count"] == 0)
    assert isinstance(data["protected_paths_count"], int)
    proc2 = _run("rate_limit_endpoint_checker.py")
    assert proc2.returncode == 0 and "Auditing sensitive endpoints" in proc2.stdout


def test_guard_inventory_json_check_and_list():
    proc = _run("guard_inventory.py", "--check", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode in (0, 1)
    assert data["mode"] == "check" and data["ok"] is (proc.returncode == 0)
    assert isinstance(data["new"], list) and isinstance(data["fixed"], list)
    listed = _run("guard_inventory.py", "--list", "--json")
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
    proc = _run("tracker_freshness.py", "--tracker", "docs/runbooks/blockers.md",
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
