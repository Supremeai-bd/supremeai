"""Tests for core/runner/agent_runner.py."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from core.runner import agent_runner


def test_contract_helpers_remain_available_from_runner_module():
    """The split keeps the existing agent_runner import surface intact."""
    payload = agent_runner.build_envelope_from_issue(
        task_id="contract-smoke",
        issue=334,
        objective="verify the extracted contract module",
        touching_files=["core/runner/**"],
    )
    assert agent_runner.load_envelope(json.dumps(payload)) == payload
    assert agent_runner.path_matches("core/runner/agent_runner.py", "core/runner")


def test_core_agent_runner_self_test():
    """Verify that core/runner/agent_runner.py passes all hermetic contract checks."""
    runner = Path(__file__).resolve().parent.parent / "agent_runner.py"
    res = subprocess.run(
        [sys.executable, str(runner), "--self-test"],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"agent_runner self-test failed:\n{res.stderr}\n{res.stdout}"
    assert "SELF-TEST OK" in res.stdout
