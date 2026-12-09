"""Unit tests for scripts/ci/pr_recovery_gate.py."""
from __future__ import annotations

from scripts.ci import pr_recovery_gate


def test_non_failed_pr_skips_recovery_mode():
    res = pr_recovery_gate.resolve_recovery_jobs(
        "Supremeai-bd/supremeai",
        "feat/x",
        {"queue:rank-1"},
        api=lambda _url: pytest_fail(),
    )
    assert res == {"recovery_mode": False, "failed_jobs": []}


def pytest_fail():
    raise AssertionError("API should not be called when hold:ci-failed is absent")


def test_failed_pr_maps_only_previously_failed_jobs():
    def fake_api(url: str):
        if "runs?" in url:
            return {"workflow_runs": [{"id": 777}]}
        if "/jobs?" in url:
            return {
                "jobs": [
                    {"name": "Tier 1: Fast Safety Gate (<30s, cloud fallback)", "conclusion": "success"},
                    {"name": "Tier 1: Scoped governance & contracts", "conclusion": "failure"},
                    {"name": "Analyze (python)", "conclusion": "failure"},
                ]
            }
        return {}

    res = pr_recovery_gate.resolve_recovery_jobs(
        "Supremeai-bd/supremeai",
        "feat/x",
        {"hold:ci-failed"},
        api=fake_api,
    )
    assert res == {"recovery_mode": True, "failed_jobs": ["codeql", "syntax-and-governance-gate"]}


def test_fail_safe_when_no_mapped_failed_jobs():
    def fake_api(url: str):
        if "runs?" in url:
            return {"workflow_runs": [{"id": 888}]}
        return {"jobs": [{"name": "Unknown Custom Job", "conclusion": "failure"}]}

    res = pr_recovery_gate.resolve_recovery_jobs(
        "Supremeai-bd/supremeai",
        "feat/x",
        {"hold:ci-failed"},
        api=fake_api,
    )
    assert res == {"recovery_mode": False, "failed_jobs": []}
