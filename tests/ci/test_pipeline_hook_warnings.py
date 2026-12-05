"""বাংলা মন্তব্য: #1498 — read-only hook warning, offline-এও commit/push আটকাবে না।"""

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.ci import check_ci_failures as check

ROOT = Path(__file__).resolve().parents[2]
SHA = "a" * 40
REPO = "Supremeai-bd/supremeai"


def run(number=10, conclusion="failure", **extra):
    return {"id": number, "workflow_id": 1, "event": "push", "run_attempt": 1,
            "head_branch": "main", "head_sha": SHA, "status": "completed",
            "conclusion": conclusion, **extra}


def api(runs, jobs=None):
    calls = []

    def get(endpoint):
        calls.append(endpoint)
        if "/commits/" in endpoint:
            return {"sha": SHA}
        if "/runs?" in endpoint:
            return {"workflow_runs": runs}
        if "/jobs?" in endpoint:
            return {"total_count": len(jobs or []), "jobs": jobs or []}
        raise AssertionError(endpoint)

    return get, calls


def test_current_failure_contains_parseable_job_and_step():
    get, calls = api([run()], [{"name": "fatal-gate", "conclusion": "failure",
                               "steps": [{"name": "pytest", "conclusion": "failure"}]}])
    rows = check.pipeline_warnings(REPO, ["main"], get)
    failure = next(r for r in rows if r["status"] == "failure")
    assert {k: failure[k] for k in ("run_id", "job_name", "conclusion", "failed_step", "url")} == {
        "run_id": 10, "job_name": "fatal-gate", "conclusion": "failure", "failed_step": "pytest",
        "url": "https://github.com/Supremeai-bd/supremeai/actions/runs/10",
    }
    assert len(calls) == 3


@pytest.mark.parametrize("conclusion", ["success", "cancelled", "neutral", "skipped", None])
def test_nonfailures_are_not_reported_as_real_failure(conclusion):
    get, calls = api([run(conclusion=conclusion)])
    rows = check.pipeline_warnings(REPO, ["main"], get)
    assert not any(r["status"] == "failure" for r in rows)
    assert not any("/jobs?" in call for call in calls)


def test_newer_success_supersedes_failed_run_and_stale_tip_is_not_main_red():
    get, _ = api([run(10), run(11, "success"), run(12, head_sha="b" * 40)])
    rows = check.pipeline_warnings(REPO, ["main"], get)
    assert not any(r["status"] == "failure" for r in rows)


def test_stale_runs_only_are_unknown_not_green():
    get, _ = api([run(head_sha="b" * 40)])
    rows = check.pipeline_warnings(REPO, ["main"], get)
    assert rows[0]["status"] == "unknown"
    assert rows[0]["reason"] == "no_current_tip_runs_in_window"


@pytest.mark.parametrize("error", [FileNotFoundError(), subprocess.TimeoutExpired("gh", 1),
                                    RuntimeError("sensitive raw server response")])
def test_offline_ratelimit_or_missing_cli_are_nonblocking_unknown(error):
    def unavailable(endpoint):
        raise error

    rows = check.pipeline_warnings(REPO, ["main"], unavailable)
    assert rows == [{"status": "unknown", "repo": REPO, "branch": "main",
                     "reason": "github_unavailable"}]
    assert "sensitive" not in json.dumps(rows)


def test_jobs_unavailable_does_not_hide_confirmed_failed_run():
    get, _ = api([run()])

    def no_jobs(endpoint):
        if "/jobs?" in endpoint:
            raise RuntimeError("unavailable")
        return get(endpoint)

    rows = check.pipeline_warnings(REPO, ["main"], no_jobs)
    assert rows[0]["status"] == "failure"
    assert rows[0]["details"] == "unavailable"


def test_details_calls_bounded_and_workflows_not_hardcoded():
    get, calls = api([run(i, workflow_id=i) for i in range(1, 11)])
    rows = check.pipeline_warnings(REPO, ["main"], get)
    assert sum("/jobs?" in c for c in calls) <= 3
    assert len([r for r in rows if r["status"] == "failure"]) == 10


def test_branch_quoted_and_duplicate_branches_not_scanned_twice():
    get, calls = api([])
    check.pipeline_warnings(REPO, ["agent/1498", "main", "main"], get)
    assert any("/commits/agent%2F1498" in c for c in calls)
    assert sum("/commits/main" in c for c in calls) == 1


def test_warn_mode_never_calls_mutating_register(monkeypatch, capsys):
    def mutation_forbidden(**kwargs):
        raise AssertionError("বাংলা: hook register scan চালাতে পারবে না")

    monkeypatch.setattr(check.pfr, "scan", mutation_forbidden)
    monkeypatch.setattr(check, "pipeline_warnings", lambda *a: [{"status": "unknown", "reason": "offline"}])
    monkeypatch.setattr("sys.argv", ["check_ci_failures.py", "--warn-only"])
    assert check.main() == 0
    line = capsys.readouterr().out.strip()
    assert line.startswith("PIPELINE_WARNING ")
    assert json.loads(line.removeprefix("PIPELINE_WARNING "))["status"] == "unknown"


def test_legacy_scan_mode_preserved(monkeypatch):
    calls = []
    monkeypatch.setattr(check.pfr, "scan", lambda **kw: calls.append(kw) or {})
    monkeypatch.setattr("sys.argv", ["check_ci_failures.py", "--dry-run"])
    assert check.main() == 0
    assert calls == [{"dry_run": True}]


def test_get_client_is_read_only_and_uses_remaining_timeout(monkeypatch):
    calls = []

    def command(args, **kw):
        calls.append((args, kw))
        return subprocess.CompletedProcess(args, 0, '{"workflow_runs": []}', "")

    monkeypatch.setattr(check.subprocess, "run", command)
    get = check.warning_client(5)
    assert get("repos/Supremeai-bd/supremeai/actions/runs") == {"workflow_runs": []}
    args, kw = calls[0]
    assert args[:4] == ["gh", "api", "--method", "GET"]
    assert 0 < kw["timeout"] <= 5
    assert not kw.get("shell")


def test_hooks_wire_same_nonblocking_warning_and_keep_blocking_guards():
    hooks = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text())["repos"][0]["hooks"]
    warning = next(h for h in hooks if h["id"] == "pipeline-failure-warning")
    assert warning["always_run"] and warning["verbose"] and not warning["pass_filenames"]
    assert warning["entry"] == "python3 scripts/ci/check_ci_failures.py --warn-only"
    push = (ROOT / ".githooks/pre-push").read_text()
    assert 'scripts/ci/check_ci_failures.py --warn-only ||' in push
    assert '"$PY" scripts/ci/run_all_guards.py $ROSTER_FLAGS' in push


def test_incomplete_rerun_is_not_a_confirmed_failure():
    get, _ = api([run(status="in_progress")])
    rows = check.pipeline_warnings(REPO, ["main"], get)
    assert not any(r["status"] == "failure" for r in rows)


def test_expired_deadline_does_not_start_subprocess(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("বাংলা: deadline শেষে network process নয়")

    monkeypatch.setattr(check.subprocess, "run", forbidden)
    with pytest.raises(TimeoutError):
        check.warning_client(0)("repos/Supremeai-bd/supremeai/actions/runs")


@pytest.mark.parametrize("bad", [None, {}, [None], [{"id": "invalid"}]])
def test_malformed_runs_are_unknown_not_green(bad):
    def get(endpoint):
        return {"sha": SHA} if "/commits/" in endpoint else {"workflow_runs": bad}

    rows = check.pipeline_warnings(REPO, ["main"], get)
    assert rows[0]["status"] == "unknown"
