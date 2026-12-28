"""Priority-retry mapping (roadmap Plan A2) — offline পরীক্ষা।

লক করা গুণ: ম্যাপিং (ব্যাটারি/গার্ড), অজানা=fallback, prior-run নির্বাচনের
নীতিমতে ফিল্টার (completed+non-cancelled; একই SHA-এর prior attempt সহ), ambiguity=None,
failed job সংগ্রহের নির্দিষ্ট ক্রম, এবং detail_text fail-closed।
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ops.ci import priority_retry_stage as stage
from ops.ci.priority_retry_map import (
    extract_failed_files,
    failed_job_names,
    lite_pytest_command,
    retryable_failed_jobs,
    select_prior_run,
)
from ops.ci.priority_retry_stage import detail_text
from ops.ci.priority_retry_stage import main as stage_main


def test_extract_failed_files_from_pytest_log():
    log = (
        "\x1b[31mFAILED tests/ci/test_pr_pipeline_efficiency.py::test_x\x1b[0m - AssertionError\n"
        "FAILED tests/ci/test_pr_pipeline_efficiency.py::test_y - assert 1 == 2\n"
        "ERROR collecting apps/core/tests/test_app.py - ImportError\n"
        "ERROR tests/unit/test_b.py::test_z - fixture 'm' not found\n"
        "FAILED ../evil.py::test_nope - x\n"
        "tests/ci/test_ok.py PASSED\n"  # FAILED ছাড়া path নয়
    )
    assert extract_failed_files(log) == [
        "apps/core/tests/test_app.py",
        "tests/ci/test_pr_pipeline_efficiency.py",
        "tests/unit/test_b.py",
    ]
    assert extract_failed_files("") == []
    assert extract_failed_files(None) == []
    assert extract_failed_files(123) == []


def test_lite_pytest_command_shape():
    cmd = lite_pytest_command(["tests/ci/test_a.py", "apps/core/tests/test_b.py"])
    assert cmd[:4] == ["python3", "-m", "pytest", "tests/ci/test_a.py"]
    assert "addopts=" in cmd and "--no-header" in cmd
    assert "--cov" not in " ".join(cmd)


def test_retryable_failed_jobs_with_ids():
    jobs = {"jobs": [
        {"name": "PR Tests (Tier 2 battery) (guards)", "id": 42, "conclusion": "failure"},
        {"name": "PR CodeQL (python)", "id": 43, "conclusion": "success"},
        {"name": "PR Tests (Tier 2 battery) (battery)", "conclusion": "timed_out"},
    ]}
    assert retryable_failed_jobs([jobs]) == [
        ("PR Tests (Tier 2 battery) (battery)", None),
        ("PR Tests (Tier 2 battery) (guards)", 42),
    ]
    assert retryable_failed_jobs([{"jobs": [5]}]) == []
    assert retryable_failed_jobs(None) == []



def test_shared_retry_scripts_cover_the_full_matrix_job_checks():
    root = Path(__file__).resolve().parents[2]
    battery = (root / "ops/ci/run_pr_battery_shard.sh").read_text(encoding="utf-8")
    guards = (root / "ops/ci/run_pr_guard_shard.sh").read_text(encoding="utf-8")

    assert "--budget-seconds 240 --stall-seconds 90" in battery
    assert "--coverage-json" in battery and "--junitxml" in battery
    assert "coverage_quality_gate.py" in battery
    assert "apps/core/tests/unit_light/test_source_discovery.py" in guards
    assert "tests/ci/test_owner_approval.py" in guards
    assert "tests/ci/test_pr_pipeline_efficiency.py" in guards
    assert "ops/ops/wiring_atlas.py --check" in guards
    assert "ops/ci/import_time_ratchet.py" in guards
    assert "ops/ci/contract_fuzz_guard.py --check --max-time 30" in guards


def test_select_prior_run_policy():
    current = "b" * 40
    runs = {"workflow_runs": [
        {"id": 1, "head_sha": "a" * 40, "status": "completed", "conclusion": "failure", "created_at": "2026-12-16T10:00:00Z"},
        {"id": 2, "head_sha": "c" * 40, "status": "completed", "conclusion": "cancelled", "created_at": "2026-12-16T14:00:00Z"},
        {"id": 3, "head_sha": current, "status": "completed", "conclusion": "failure", "created_at": "2026-12-16T12:00:00Z"},
        {"id": 4, "head_sha": "d" * 40, "status": "in_progress", "conclusion": None, "created_at": "2026-12-16T13:00:00Z"},
        {"id": 5, "head_sha": "e" * 40, "status": "completed", "conclusion": "success", "created_at": "2026-12-16T09:00:00Z"},
    ]}
    # একই current-sha-এর completed prior run (id3) এখন গ্রহণযোগ্য (owner direction
    # ২০২৬-১২-২১) — সর্বশেষ তৈরি সেটাই; re-trigger/review re-run-এ discovery এখানেই
    # পড়ে। সর্বশেষ eligible: id3 (12:00) > id1 (10:00) > id5 (09:00)।
    picked = select_prior_run([runs], current)
    assert picked is not None and picked["id"] == 3
    # Workflow-level cancellation can still contain a completed failed job; the
    # discovery stage opts in to inspect that run after cancellation — id2 (14:00)
    # তখনই সর্বশেষ eligible হয়।
    cancelled_pick = select_prior_run([runs], current, allow_cancelled=True)
    assert cancelled_pick is not None and cancelled_pick["id"] == 2
    # default-এ cancelled (id2) বাদ; in_progress (id4) কখনো নয়।
    # সব অনুপযুক্ত হলে None (fallback)
    none_runs = {"workflow_runs": [runs["workflow_runs"][1], runs["workflow_runs"][3]]}
    assert select_prior_run([none_runs], current) is None
    # অপ্রত্যাশিত আকৃতি = ambiguity → None
    assert select_prior_run([{"workflow_runs": ["oops"]}], current) is None
    assert select_prior_run("not-a-list", current) is None


def test_failed_job_names_collection():
    jobs = {"jobs": [
        {"name": "PR Tests (Tier 2 battery) (battery)", "conclusion": "failure"},
        {"name": "PR Tests (Tier 2 battery) (guards)", "conclusion": "timed_out"},
        {"name": "PR Checks (Tier 1: syntax + guards + fast suite + readiness)", "conclusion": "success"},
        {"name": "Auto-Merge (enable squash)", "conclusion": "skipped"},
        {"name": "PR CodeQL (python)", "conclusion": "cancelled"},
    ]}
    names = failed_job_names([jobs])
    assert names == [
        "PR Tests (Tier 2 battery) (battery)",
        "PR Tests (Tier 2 battery) (guards)",
    ]  # sorted; timed_out retry-যোগ্য; success/skipped/cancelled নয়
    # malformed → fallback খালি
    assert failed_job_names([{"jobs": [5]}]) == []
    assert failed_job_names(None) == []


def test_discover_reads_latest_attempt_jobs_from_supported_endpoint(monkeypatch):
    calls = []
    prior_run = {
        # workflow_run.head_sha is the PR merge commit; the nested head.sha is
        # the source commit that --current-sha identifies.
        "id": 101, "head_sha": "m" * 40, "status": "completed", "conclusion": "failure",
        "created_at": "2026-12-14T10:00:00Z",
        "pull_requests": [{"number": 7, "head": {"sha": "a" * 40}}],
    }

    def fake_api(url, token):
        calls.append((url, token))
        if "/actions/workflows/ci-pr.yml/runs?" in url:
            return 200, {"workflow_runs": [prior_run]}
        if url.endswith("/actions/runs/101/jobs?filter=latest&per_page=100"):
            return 200, {"jobs": [
                {"name": "PR Tests (Tier 2 battery) (guards)", "conclusion": "failure"},
                {"name": "PR CodeQL (python)", "conclusion": "cancelled"},
            ]}
        raise AssertionError(url)

    monkeypatch.setattr(stage, "_api_json", fake_api)
    assert stage.discover_failed_jobs("org/repo", "read-token", "ci-pr.yml", 7, "b" * 40) == [
        "PR Tests (Tier 2 battery) (guards)"
    ]
    assert calls == [
        ("https://api.github.com/repos/org/repo/actions/workflows/ci-pr.yml/runs?event=pull_request&per_page=30", "read-token"),
        ("https://api.github.com/repos/org/repo/actions/runs/101/jobs?filter=latest&per_page=100", "read-token"),
    ]
    assert all("/attempts/latest/jobs" not in url for url, _token in calls)


def test_discover_retries_failed_jobs_from_a_failure_cancelled_run(monkeypatch):
    cancelled_run = {
        "id": 104, "head_sha": "synthetic-merge-sha", "status": "completed", "conclusion": "cancelled",
        "created_at": "2026-12-14T10:00:00Z",
        "pull_requests": [{"number": 7, "head": {"sha": "a" * 40}}],
    }

    def fake_api(url, _token):
        if "/actions/workflows/ci-pr.yml/runs?" in url:
            return 200, {"workflow_runs": [cancelled_run]}
        if url.endswith("/actions/runs/104/jobs?filter=latest&per_page=100"):
            return 200, {"jobs": [
                {"name": "PR Tests (Tier 2 battery) (guards)", "conclusion": "failure"},
                {"name": "PR Tests (Tier 2 battery) (battery)", "conclusion": "cancelled"},
            ]}
        raise AssertionError(url)

    monkeypatch.setattr(stage, "_api_json", fake_api)
    assert stage.discover_failed_jobs("org/repo", "read-token", "ci-pr.yml", 7, "b" * 40) == [
        "PR Tests (Tier 2 battery) (guards)"
    ]


def test_discover_uses_same_head_prior_attempt(monkeypatch):
    """একই head SHA-এর completed failure run = একই commit-এর আগের attempt —
    সেটাই priority-retry-এর প্রাথমিক উৎস (owner direction ২০২৬-১২-২১)।"""
    run_for_current_head = {
        "id": 102, "head_sha": "synthetic-merge-sha", "status": "completed", "conclusion": "failure",
        "created_at": "2026-12-14T10:00:00Z",
        "pull_requests": [{"number": 7, "head": {"sha": "b" * 40}}],
    }

    def fake_api(url, _token):
        if "/actions/workflows/ci-pr.yml/runs?" in url:
            return 200, {"workflow_runs": [run_for_current_head]}
        if url.endswith("/actions/runs/102/jobs?filter=latest&per_page=100"):
            return 200, {"jobs": [
                {"name": "PR Tests (Tier 2 battery) (guards)", "conclusion": "failure"},
                {"name": "PR CodeQL (python)", "conclusion": "cancelled"},
            ]}
        raise AssertionError(url)

    monkeypatch.setattr(stage, "_api_json", fake_api)
    assert stage.discover_failed_jobs("org/repo", "read-token", "ci-pr.yml", 7, "b" * 40) == [
        "PR Tests (Tier 2 battery) (guards)"
    ]


def test_discover_uses_branch_scoped_window_without_event_filter(monkeypatch):
    """head_branch থাকলে `branch=` window (event filter নয়) — pull_request_review
    run-ও আসে, ৩০-run unscoped window-তে অন্য PR এই PR-এর prior run ঢাকত না।"""
    calls = []
    prior = {
        "id": 105, "head_sha": "merge-sha", "status": "completed", "conclusion": "failure",
        "created_at": "2026-12-14T10:00:00Z",
        "pull_requests": [{"number": 7, "head": {"sha": "a" * 40}}],
    }

    def fake_api(url, _token):
        calls.append(url)
        if "/actions/workflows/ci-pr.yml/runs?" in url:
            return 200, {"workflow_runs": [prior]}
        if url.endswith("/actions/runs/105/jobs?filter=latest&per_page=100"):
            return 200, {"jobs": [{"name": "PR Tests (Tier 2 battery) (battery)", "conclusion": "failure"}]}
        raise AssertionError(url)

    monkeypatch.setattr(stage, "_api_json", fake_api)
    assert stage.discover_failed_jobs(
        "org/repo", "read-token", "ci-pr.yml", 7, "b" * 40, head_branch="arena/xyz"
    ) == ["PR Tests (Tier 2 battery) (battery)"]
    assert calls[0] == (
        "https://api.github.com/repos/org/repo/actions/workflows/ci-pr.yml/runs"
        "?branch=arena%2Fxyz&per_page=10"
    )
    assert "event=pull_request" not in calls[0]


@pytest.mark.parametrize(
    ("failed_name", "log_text", "expected_retry", "expected_files"),
    [
        ("PR Tests (Tier 2 battery) (guards)",
         "FAILED tests/ci/test_priority_retry_map.py::test_a - AssertionError\n", "true",
         ["tests/ci/test_priority_retry_map.py"]),
        ("PR CodeQL (python)", "some codeql output, no pytest failures\n", "false", []),
    ],
)
def test_discover_output_flags_retries_only_with_failed_files(tmp_path, monkeypatch, capsys, failed_name, log_text, expected_retry, expected_files):
    import json

    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_REPOSITORY", "org/repo")
    monkeypatch.setenv("GH_TOKEN", "read-token")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))

    def fake_api(url, _token):
        if "/actions/workflows/ci-pr.yml/runs?" in url:
            return 200, {"workflow_runs": [{
                "id": 103, "head_sha": "merge-sha", "status": "completed", "conclusion": "failure",
                "created_at": "2026-12-14T10:00:00Z",
                "pull_requests": [{"number": 7, "head": {"sha": "a" * 40}}],
            }]}
        if url.endswith("/actions/runs/103/jobs?filter=latest&per_page=100"):
            return 200, {"jobs": [{"name": failed_name, "id": 9001, "conclusion": "failure"}]}
        raise AssertionError(url)

    def fake_text(url, _token):
        assert url.endswith("/actions/jobs/9001/logs"), url
        return 200, log_text

    monkeypatch.setattr(stage, "_api_json", fake_api)
    monkeypatch.setattr(stage, "_api_text", fake_text)
    jobs_file = tmp_path / "jobs.json"
    assert stage_main([
        "--discover", "--current-sha", "b" * 40, "--pr", "7", "--jobs-file", str(jobs_file)
    ]) == 0
    assert output.read_text(encoding="utf-8").strip() == f"has_retries={expected_retry}"
    assert json.loads(jobs_file.read_text(encoding="utf-8")) == {
        "jobs": [failed_name], "files": expected_files}
    if expected_retry == "false":
        assert "no lite retry files" in capsys.readouterr().out



def test_run_mapped_runs_only_failed_files_lite(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    jobs_file = tmp_path / "jobs.json"
    jobs_file.write_text(json.dumps({
        "jobs": ["PR Tests (Tier 2 battery) (guards)"],
        "files": ["tests/ci/test_a.py", "apps/core/tests/test_b.py"],
    }), encoding="utf-8")
    calls = []
    rc = [0]

    def fake_run(command, *, check):
        calls.append((command, check))
        return SimpleNamespace(returncode=rc[0])

    monkeypatch.setattr(stage.subprocess, "run", fake_run)
    assert stage_main(["--run-mapped", "--jobs-file", str(jobs_file)]) == 0
    assert calls == [(
        ["python3", "-m", "pytest", "tests/ci/test_a.py", "apps/core/tests/test_b.py",
         "-q", "-p", "no:cacheprovider", "-o", "addopts=", "--no-header"],
        False,
    )]
    rc[0] = 1  # আসল test failure → fail-fast gate
    assert stage_main(["--run-mapped", "--jobs-file", str(jobs_file)]) == 1
    rc[0] = 2  # lite env collection ত্রুটি → fallback (full lane সিদ্ধান্ত নেবে)
    assert stage_main(["--run-mapped", "--jobs-file", str(jobs_file)]) == 0



def test_stage_discover_and_run_modes_are_safe(tmp_path, monkeypatch):
    """API ছাড়া discover = খালি retry তালিকা, exit 0; খালি run-mapped = exit 0।"""
    jobs_file = tmp_path / "jobs.json"
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    rc = stage_main(["--discover", "--current-sha", "f" * 40, "--jobs-file", str(jobs_file)])
    assert rc == 0
    import json
    assert json.loads(jobs_file.read_text()) == {"jobs": [], "files": []}
    rc2 = stage_main(["--run-mapped", "--jobs-file", str(jobs_file)])
    assert rc2 == 0  # কিছু ম্যাপ না হলে ব্যর্থ নয়


def test_detail_text_fail_closed():
    assert detail_text("retry_pass") != "n/a"
    assert detail_text("অজানা-কোড") == "n/a"
    assert detail_text(123) == "n/a"
