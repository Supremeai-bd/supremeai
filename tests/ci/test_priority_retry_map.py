"""Priority-retry mapping (roadmap Plan A2) — offline পরীক্ষা।

লক করা গুণ: ম্যাপিং (ব্যাটারি/গার্ড), অজানা=fallback, prior-run নির্বাচনের
নীতিমতে ফিল্টার (completed+non-cancelled+ভিন্ন SHA), ambiguity=None,
failed job সংগ্রহের নির্দিষ্ট ক্রম, এবং detail_text fail-closed।
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.ci.priority_retry_map import (
    failed_job_names,
    map_jobs_to_commands,
    select_prior_run,
)
from scripts.ci import priority_retry_stage as stage
from scripts.ci.priority_retry_stage import detail_text, main as stage_main


def test_map_jobs_to_commands_known_and_unknown():
    commands, unmapped = map_jobs_to_commands([
        "PR Checks (Tier 1: syntax + guards + fast suite + readiness)",
        "PR Tests (Tier 2 battery) (battery)",
        "PR Tests (Tier 2 battery) (guards)",
        "PR CodeQL (python)",
    ])
    assert unmapped == ["PR CodeQL (python)"]  # অজানা → fallback
    # ব্যর্থ Tier-1 Checks ও দুটো failed matrix job-ই তাদের সম্পূর্ণ shared runner script-এ rerun হয়.
    assert commands == [
        ["bash", "scripts/ci/run_pr_checks_retry.sh"],
        ["bash", "scripts/ci/run_pr_battery_shard.sh"],
        ["bash", "scripts/ci/run_pr_guard_shard.sh"],
    ]
    # সুনির্দিষ্ট ক্রম (sorted set) — পুনরাবৃত্তি নেই
    commands2, unmapped2 = map_jobs_to_commands([
        "PR Tests (Tier 2 battery) (guards)",
        "PR Tests (Tier 2 battery) (guards)",
    ])
    assert unmapped2 == [] and commands2 == [["bash", "scripts/ci/run_pr_guard_shard.sh"]]


def test_shared_retry_scripts_cover_the_full_matrix_job_checks():
    root = Path(__file__).resolve().parents[2]
    battery = (root / "scripts/ci/run_pr_battery_shard.sh").read_text(encoding="utf-8")
    guards = (root / "scripts/ci/run_pr_guard_shard.sh").read_text(encoding="utf-8")

    assert "--budget-seconds 240 --stall-seconds 90" in battery
    assert "--coverage-json" in battery and "--junitxml" in battery
    assert "coverage_quality_gate.py" in battery
    assert "core/tests/unit_light/test_source_discovery.py" in guards
    assert "tests/ci/test_owner_approval.py" in guards
    assert "tests/ci/test_pr_pipeline_efficiency.py" in guards
    assert "scripts/ops/wiring_atlas.py --check" in guards
    assert "scripts/ci/import_time_ratchet.py" in guards
    assert "scripts/ci/contract_fuzz_guard.py --check --max-time 30" in guards


def test_select_prior_run_policy():
    current = "b" * 40
    runs = {"workflow_runs": [
        {"id": 1, "head_sha": "a" * 40, "status": "completed", "conclusion": "failure", "created_at": "2026-12-16T10:00:00Z"},
        {"id": 2, "head_sha": "c" * 40, "status": "completed", "conclusion": "cancelled", "created_at": "2026-12-16T11:00:00Z"},
        {"id": 3, "head_sha": current, "status": "completed", "conclusion": "failure", "created_at": "2026-12-16T12:00:00Z"},
        {"id": 4, "head_sha": "d" * 40, "status": "in_progress", "conclusion": None, "created_at": "2026-12-16T13:00:00Z"},
        {"id": 5, "head_sha": "e" * 40, "status": "completed", "conclusion": "success", "created_at": "2026-12-16T09:00:00Z"},
    ]}
    # উপযুক্ত: id1 (failure) ও id5 (success) — নির্বাচন সর্বশেষ তৈরি: id1
    picked = select_prior_run([runs], current)
    assert picked is not None and picked["id"] == 1
    # Workflow-level cancellation can still contain a completed failed job; the
    # discovery stage opts in to inspect that run after cancellation.
    cancelled_pick = select_prior_run([runs], current, allow_cancelled=True)
    assert cancelled_pick is not None and cancelled_pick["id"] == 2
    # cancelled (id2) is excluded by default; current-sha (id3) and incomplete (id4) never qualify.
    # সব অনুপযুক্ত হলে None (fallback)
    none_runs = {"workflow_runs": [runs["workflow_runs"][1], runs["workflow_runs"][2], runs["workflow_runs"][3]]}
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


def test_discover_does_not_mistake_same_pr_head_for_an_older_run(monkeypatch):
    run_for_current_head = {
        "id": 102, "head_sha": "synthetic-merge-sha", "status": "completed", "conclusion": "failure",
        "created_at": "2026-12-14T10:00:00Z",
        "pull_requests": [{"number": 7, "head": {"sha": "b" * 40}}],
    }

    def fake_api(url, _token):
        if "/actions/workflows/ci-pr.yml/runs?" in url:
            return 200, {"workflow_runs": [run_for_current_head]}
        raise AssertionError("same-head workflow must not request job details")

    monkeypatch.setattr(stage, "_api_json", fake_api)
    assert stage.discover_failed_jobs("org/repo", "read-token", "ci-pr.yml", 7, "b" * 40) == []


@pytest.mark.parametrize(
    ("failed_name", "expected_retry"),
    [("PR Tests (Tier 2 battery) (guards)", "true"), ("PR CodeQL (python)", "false")],
)
def test_discover_output_installs_dependencies_only_for_mapped_jobs(tmp_path, monkeypatch, capsys, failed_name, expected_retry):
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
            return 200, {"jobs": [{"name": failed_name, "conclusion": "failure"}]}
        raise AssertionError(url)

    monkeypatch.setattr(stage, "_api_json", fake_api)
    jobs_file = tmp_path / "jobs.json"
    assert stage_main([
        "--discover", "--current-sha", "b" * 40, "--pr", "7", "--jobs-file", str(jobs_file)
    ]) == 0
    assert output.read_text(encoding="utf-8").strip() == f"has_retries={expected_retry}"
    assert json.loads(jobs_file.read_text(encoding="utf-8")) == [failed_name]
    if expected_retry == "false":
        assert "unmapped" in capsys.readouterr().out


def test_run_mapped_executes_the_complete_shared_shard_runners(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    jobs_file = tmp_path / "jobs.json"
    jobs_file.write_text(json.dumps([
        "PR Tests (Tier 2 battery) (guards)",
        "PR Tests (Tier 2 battery) (battery)",
    ]), encoding="utf-8")
    calls = []

    def fake_run(command, *, check):
        calls.append((command, check))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(stage.subprocess, "run", fake_run)
    assert stage_main(["--run-mapped", "--jobs-file", str(jobs_file)]) == 0
    assert calls == [
        (["bash", "scripts/ci/run_pr_battery_shard.sh"], False),
        (["bash", "scripts/ci/run_pr_guard_shard.sh"], False),
    ]


def test_stage_discover_and_run_modes_are_safe(tmp_path, monkeypatch):
    """API ছাড়া discover = খালি retry তালিকা, exit 0; খালি run-mapped = exit 0।"""
    jobs_file = tmp_path / "jobs.json"
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    rc = stage_main(["--discover", "--current-sha", "f" * 40, "--jobs-file", str(jobs_file)])
    assert rc == 0
    import json
    assert json.loads(jobs_file.read_text()) == []
    rc2 = stage_main(["--run-mapped", "--jobs-file", str(jobs_file)])
    assert rc2 == 0  # কিছু ম্যাপ না হলে ব্যর্থ নয়


def test_detail_text_fail_closed():
    assert detail_text("retry_pass") != "n/a"
    assert detail_text("অজানা-কোড") == "n/a"
    assert detail_text(123) == "n/a"
