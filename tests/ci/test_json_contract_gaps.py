"""C1 gap closure: module_layout_guard + pr_ci_runs --json contracts (P5).

verification_labs scan labs আগে এই দুটোকে JSON-contract gap হিসেবে
রিপোর্ট করত; এখন দুটোতেই --json আছে (stdout pure, human লাইন stderr-এ)।
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops" / "ci"))
import pr_ci_runs as runs  # noqa: E402


def _run_guard(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "ops/ci/module_layout_guard.py"), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300)


def test_module_layout_report_json():
    proc = _run_guard("--report", "--json")
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert {"production_files", "flat_core_modules", "duplicate_basenames"} <= set(data)


def test_module_layout_check_json():
    proc = _run_guard("--check", "--json")
    data = json.loads(proc.stdout)  # stdout pure JSON
    assert data["mode"] == "check" and isinstance(data["problems"], list)
    assert {"flat", "duplicate", "sys_path", "production_files"} <= set(data["counts"])
    # exit code ও ok মেলে
    assert (proc.returncode == 0) == data["ok"]


def test_module_layout_self_test_json():
    proc = _run_guard("--self-test", "--json")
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
