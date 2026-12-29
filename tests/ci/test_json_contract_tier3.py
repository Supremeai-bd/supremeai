"""C1 tier-3: --json contracts for battery/gateway/brain-shadow/active-slot."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(script: str, *args: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(ROOT / "ops/ci" / script), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300, env=env)


def test_battery_status_summary_json_missing_file(tmp_path):
    proc = _run("battery_status_summary.py", "--json", str(tmp_path / "nope.json"))
    data = json.loads(proc.stdout)
    assert proc.returncode == 0  # diagnostic, never a gate (documented contract)
    assert data["exists"] is False and data["status"] is None
    assert data["error"] and data["lines"] == [data["error"]]


def test_battery_status_summary_json_with_status_file(tmp_path):
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps(
        {"outcome": "clean", "pytest_exit": 0, "elapsed_seconds": 12.5,
         "halted_by": None, "where": None}), encoding="utf-8")
    proc = _run("battery_status_summary.py", str(status_file), "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0 and data["exists"] is True
    assert data["status"]["outcome"] == "clean" and data["error"] is None
    assert any("outcome=clean" in line for line in data["lines"])
    # default text mode unchanged
    proc2 = _run("battery_status_summary.py", str(status_file))
    assert proc2.returncode == 0 and "budget-guard status:" in proc2.stdout


def test_check_gateway_context_json():
    proc = _run("check_gateway_context.py", "--json")
    data = json.loads(proc.stdout)
    assert data["total_sites"] >= 1 and isinstance(data["violations"], list)
    assert data["ok"] == (not data["violations"]) and "baseline" in data
    assert proc.returncode == 0
    proc2 = _run("check_gateway_context.py")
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
    proc = _run("active_slot_status.py", "--dry-run", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0 and data["dry_run"] is True
    assert [s["role"] for s in data["slots"]] == [
        "API / Gateway", "Worker", "MCP Tower", "Tiny AI Brain"]
    assert data["slots"][0]["slot_a"] == {"key": "api_blue", "status": "dry-run"}
    assert data["slots"][-1]["slot_b"] is None  # dedicated brain slot
    assert data["markdown"].startswith("### 🔀 Active Backend Slot Status")
    # default markdown path unchanged (step-summary consumers)
    proc2 = _run("active_slot_status.py", "--dry-run")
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
