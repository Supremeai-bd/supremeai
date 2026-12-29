"""Connections board — ops/ci/connections_check.py (presence-only, no leaks)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECRET = "fake-secret-value-do-not-print"


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "connections_under_test", ROOT / "ops/ci/connections_check.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _clean_env(**overrides):
    env = dict(os.environ)
    for name, _label, _hint in _load_module().ENV_CHECKS:
        env.pop(name, None)
    env.update(overrides)
    return env


def test_board_json_never_leaks_values():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "ops/ci/connections_check.py"), "--json"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120,
        env=_clean_env(MISTRAL_API_KEY=SECRET))
    assert proc.returncode == 0
    assert SECRET not in proc.stdout  # মান কখনো ছাপে না
    board = json.loads(proc.stdout)
    by_target = {c["target"]: c for c in board["checks"]}
    assert by_target["MISTRAL_API_KEY"]["present"] is True
    assert by_target["MISTRAL_API_KEY"]["status"] == "connected"
    assert by_target["SUPABASE_URL"]["present"] is False
    assert by_target["SUPABASE_URL"]["status"] == "not_configured"
    assert by_target["SUPABASE_URL"]["hint"]
    summary = board["summary"]
    assert summary["total"] == summary["connected"] + summary["not_configured"]


def test_text_mode_exit_zero_with_hints():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "ops/ci/connections_check.py")],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120,
        env=_clean_env())
    assert proc.returncode == 0  # diagnostic board, gate নয়
    assert "NOT CONFIGURED" in proc.stdout and "MISTRAL_API_KEY" in proc.stdout


def test_build_board_pure_file_checks_present():
    mod = _load_module()
    board = mod.build_board(environ={}, root=ROOT)
    file_checks = [c for c in board["checks"] if c["kind"] == "file"]
    assert file_checks and all(c["present"] for c in file_checks)
    env_checks = [c for c in board["checks"] if c["kind"] == "env"]
    assert env_checks and not any(c["present"] for c in env_checks)
