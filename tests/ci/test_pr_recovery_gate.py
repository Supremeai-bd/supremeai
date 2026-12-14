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
            return {"workflow_runs": [{"id": 777, "event": "pull_request"}]}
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
            return {"workflow_runs": [{"id": 888, "event": "pull_request"}]}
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


def _runs_api(runs: list[dict], jobs_by_run: dict[int, list[dict]], calls: list[str] | None = None):
    def fake_api(url: str):
        if calls is not None:
            calls.append(url)
        if "/runs?" in url:
            return {"workflow_runs": [{"event": "pull_request", **run} for run in runs]}
        run_id = int(url.split("/runs/")[1].split("/")[0])
        return {"jobs": jobs_by_run.get(run_id, [])}
    return fake_api


def test_fail_fast_cancelled_run_still_yields_its_failed_jobs():
    # বাংলা (R1): লাল run-এর ৭৮% fail-fast-এ `cancelled` — আগে `status=failure` query এগুলো দেখতই না।
    calls: list[str] = []
    api = _runs_api([{"id": 1, "conclusion": "cancelled"}],
                    {1: [{"name": "Tier 1: Runtime Readiness & Boundaries (<30s, cloud fallback)", "conclusion": "failure"},
                         {"name": "Tier 2: Heavy Test Battery (GitHub Ubuntu - Priority 3)", "conclusion": "cancelled"}]},
                    calls)
    res = pr_recovery_gate.resolve_recovery_jobs("o/r", "feat/x", {"hold:ci-failed"}, api=api)
    assert res == {"recovery_mode": True, "failed_jobs": ["runtime-readiness"]}
    # বাংলা (#2220 ধাপ ৪খ): event filter client-side (`pr_ci_runs`) — dispatch PR run-ও দেখা যায়
    assert "status=completed" in calls[0] and "event=" not in calls[0] and "status=failure" not in calls[0]


def test_superseded_cancelled_run_without_failures_falls_back_to_the_previous_run():
    api = _runs_api([{"id": 2, "conclusion": "cancelled"}, {"id": 1, "conclusion": "failure"}],
                    {2: [{"name": "Tier 1: Fast Safety Gate (<30s, cloud fallback)", "conclusion": "cancelled"}],
                     1: [{"name": "Tier 1: Fast Safety Gate (<30s, cloud fallback)", "conclusion": "failure"}]})
    res = pr_recovery_gate.resolve_recovery_jobs("o/r", "feat/x", {"hold:ci-failed"}, api=api)
    assert res == {"recovery_mode": True, "failed_jobs": ["fast-gate"]}


def test_latest_success_or_unmapped_failure_means_full_run():
    ok = _runs_api([{"id": 3, "conclusion": "success"}, {"id": 1, "conclusion": "failure"}],
                   {1: [{"name": "Analyze (python)", "conclusion": "failure"}]})
    assert pr_recovery_gate.resolve_recovery_jobs("o/r", "b", {"hold:ci-failed"}, api=ok)["recovery_mode"] is False
    unmapped = _runs_api([{"id": 4, "conclusion": "failure"}, {"id": 1, "conclusion": "failure"}],
                         {4: [{"name": "PR Verification", "conclusion": "failure"}],
                          1: [{"name": "Analyze (python)", "conclusion": "failure"}]})
    assert pr_recovery_gate.resolve_recovery_jobs("o/r", "b", {"hold:ci-failed"}, api=unmapped)["recovery_mode"] is False


def test_guardian_and_fatal_gate_failures_are_recoverable():
    # বাংলা (R2): আগে ম্যাপে ছিল না → খালি তালিকা → প্রতি push-এ পুরো run।
    api = _runs_api([{"id": 5, "conclusion": "cancelled"}],
                    {5: [{"name": "Tier 1: Guardian review & semantic preflight", "conclusion": "failure"},
                         {"name": "Tier 1: Cheap fatal syntax & workflow checks", "conclusion": "failure"}]})
    res = pr_recovery_gate.resolve_recovery_jobs("o/r", "b", {"hold:ci-failed"}, api=api)
    assert res == {"recovery_mode": True, "failed_jobs": ["fatal-gate", "guardian-preflight"]}


def test_live_labels_override_stale_payload_and_fail_safe_to_payload():
    # বাংলা (R3): rank ফেরার পর rerun-এর payload-এ বাসি hold:ci-failed থাকে — live label জিতবে।
    stale = {"hold:ci-failed", "queue:rank-1"}
    assert pr_recovery_gate.live_labels("o/r", "12", stale,
                                        api=lambda url: [{"name": "queue:rank-1"}]) == {"queue:rank-1"}

    def boom(url):
        raise RuntimeError("api down")

    assert pr_recovery_gate.live_labels("o/r", "12", stale, api=boom) == stale
    assert pr_recovery_gate.live_labels("o/r", "", stale, api=boom) == stale


def test_main_uses_live_labels(monkeypatch):
    seen = {}

    def fake_resolve(repo, branch, labels):
        seen["labels"] = labels
        return {"recovery_mode": False, "failed_jobs": []}

    monkeypatch.setattr("sys.argv", ["pr_recovery_gate.py"])
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("HEAD_REF", "b")
    monkeypatch.setenv("PR_LABELS", "hold:ci-failed")
    monkeypatch.setenv("PR_NUMBER", "7")
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.setattr(pr_recovery_gate, "resolve_recovery_jobs", fake_resolve)
    monkeypatch.setattr(pr_recovery_gate, "_gh_api", lambda url: [{"name": "queue:rank-1"}])
    assert pr_recovery_gate.main() == 0
    assert seen["labels"] == {"queue:rank-1"}


def test_restore_job_sees_every_recoverable_job():
    import yaml
    from pathlib import Path

    wf = yaml.safe_load((Path(__file__).resolve().parents[2] / ".github/workflows/unified-pipeline.yml").read_text())
    needs = set(wf["jobs"]["recovery-restore-rank"]["needs"])
    assert {key for _marker, key in pr_recovery_gate.JOB_NAME_MAP} <= needs
    gate_env = next(s for s in wf["jobs"]["resolve-execution-tier"]["steps"] if s.get("id") == "recovery-gate")["env"]
    assert "PR_NUMBER" in gate_env
