"""C1 tier-7: --json contracts for semgrep/silent-failure/public-surface guards."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "ops/ci" / script), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300)


def test_semgrep_guard_json(tmp_path):
    probe = tmp_path / "clean_probe.py"
    probe.write_text("x = 1\n", encoding="utf-8")
    proc = _run("semgrep_guard.py", "--files", str(probe), "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode in (0, 1)
    assert data["files_scanned"] == 1 and isinstance(data["errors"], list)
    assert data["ok"] is (proc.returncode == 0)
    proc2 = _run("semgrep_guard.py", "--files", str(probe))
    assert proc2.returncode == proc.returncode


def test_silent_failure_guard_json():
    proc = _run("silent_failure_guard.py", "--check", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode in (0, 1)
    assert data["ok"] is (proc.returncode == 0)
    if not data["ok"]:
        assert data["stage"] in ("workflows", "empty_excepts")
    proc2 = _run("silent_failure_guard.py", "--check")
    assert proc2.returncode == proc.returncode


def test_public_surface_guard_json():
    proc = _run("public_surface_guard.py", "--check", "--json")
    data = json.loads(proc.stdout)
    assert data["ok"] is (proc.returncode == 0)
    assert isinstance(data["errors"], list)
    proc2 = _run("public_surface_guard.py", "--check")
    assert proc2.returncode == proc.returncode
    assert ("[PASS] public_surface_guard" in proc2.stdout) is data["ok"]
