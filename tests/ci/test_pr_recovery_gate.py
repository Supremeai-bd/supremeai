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


def _needs(**results):
    return {job: {"result": result} for job, result in results.items()}


def test_restore_requires_every_recovery_job_to_succeed():
    ok, reason = pr_recovery_gate.recovery_jobs_passed(
        _needs(**{"fast-gate": "success", "codeql": "success"}), ",codeql,fast-gate,")
    assert (ok, reason) == (True, "all_recovery_jobs_succeeded")


def test_skipped_recovery_jobs_never_restore_rank():
    # বাংলা: #1978-এ admin-hold সব job skip করেছিল, তবু rank ফিরেছিল — এখন আর নয়।
    ok, reason = pr_recovery_gate.recovery_jobs_passed(
        _needs(**{"fast-gate": "skipped", "codeql": "skipped"}), ",codeql,fast-gate,")
    assert not ok and reason == "codeql=skipped"


def test_missing_or_empty_recovery_evidence_is_not_success():
    assert pr_recovery_gate.recovery_jobs_passed(_needs(codeql="success"), ",codeql,fast-gate,") == (
        False, "fast-gate=missing")
    assert pr_recovery_gate.recovery_jobs_passed(_needs(codeql="success"), "") == (False, "no_recovery_jobs")


def test_verify_cli_exit_codes(monkeypatch, capsys):
    import json
    monkeypatch.setattr("sys.argv", ["pr_recovery_gate.py", "verify"])
    monkeypatch.setenv("RECOVERY_JOBS", ",fast-gate,")
    monkeypatch.setenv("NEEDS_JSON", json.dumps(_needs(**{"fast-gate": "success"})))
    assert pr_recovery_gate.main() == 0
    monkeypatch.setenv("NEEDS_JSON", "not json")
    assert pr_recovery_gate.main() == 1
    assert '"recovery_verified": false' in capsys.readouterr().out
