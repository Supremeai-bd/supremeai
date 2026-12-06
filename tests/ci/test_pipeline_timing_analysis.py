"""বাংলা মন্তব্য: baseline সত্যতা, missing evidence ও read-only সংগ্রহের regression।"""

from __future__ import annotations

import importlib.util
import json
from copy import deepcopy
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[2] / "scripts/ci/analyze_pipeline_timing.py"
spec = importlib.util.spec_from_file_location("pipeline_timing", MODULE)
timing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(timing)


def ts(second):
    return f"2026-12-04T00:{second // 60:02d}:{second % 60:02d}Z"


def job(name, start, end, conclusion="success", steps=None):
    return {
        "name": name,
        "status": "completed",
        "conclusion": conclusion,
        "started_at": ts(start),
        "completed_at": ts(end),
        "steps": steps or [],
    }


def run():
    return {
        "id": 10,
        "run_attempt": 1,
        "event": "pull_request",
        "head_sha": "abc",
        "status": "completed",
        "conclusion": "success",
        "created_at": ts(0),
        "run_started_at": ts(10),
        "jobs_complete": True,
        "jobs": [
            job("Tier 1: Fast Safety Gate", 10, 30),
            job("Tier 1: Runtime Readiness", 10, 40),
            job("Tier 1: Scoped governance & contracts", 10, 100),
            job("Tier 2: Heavy Test Battery (GitHub Ubuntu)", 102, 162),
        ],
    }


def dataset(*runs):
    return {"schema": "pipeline-timing-input/1", "runs": list(runs)}


def test_observed_metrics_are_separate_from_overlap_window():
    result = timing.summarize_run(run())
    assert result["initial_wait_s"] == 10
    assert result["active_span_s"] == 152
    assert result["runner_execution_s"] == 200
    assert result["peak_active_jobs"] == 3
    assert result["successful_governance_overlap_window_s"] == 60
    assert result["heavy_jobs"][0]["duration_s"] == 60
    assert "predicted_savings_s" not in result


def test_missing_prerequisite_is_not_zero_delay():
    data = run()
    data["jobs"].pop(1)
    assert timing.summarize_run(data)["successful_governance_overlap_window_s"] is None


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "skipped", None])
def test_non_success_prerequisite_prevents_overlap_claim(conclusion):
    data = run()
    data["jobs"][0]["conclusion"] = conclusion
    assert timing.summarize_run(data)["successful_governance_overlap_window_s"] is None


def test_failed_governance_and_cancel_observation_do_not_claim_waste():
    data = run()
    gov = data["jobs"][2]
    gov["conclusion"] = "failure"
    gov["steps"] = [{"name": "guard roster", "conclusion": "failure"}]
    data["jobs"].append(job("Fail-Fast: Cancel Run on Tier 1 Failure", 120, 130))
    result = timing.summarize_run(data)
    assert result["failed_governance_after_prereqs_s"] == 60
    assert result["successful_governance_overlap_window_s"] is None
    assert result["governance_failed_steps"] == [
        {"name": "guard roster", "conclusion": "failure"}
    ]
    assert result["first_tier1_failure_to_cancel_start_s"] == 20
    assert result["first_tier1_failure_to_cancel_job_end_s"] == 30
    assert "wasted_compute_s" not in result


def test_duplicate_role_names_are_not_silently_selected():
    data = run()
    data["jobs"].append(deepcopy(data["jobs"][2]))
    assert timing.summarize_run(data)["governance_conclusion"] is None


def test_missing_job_page_does_not_claim_complete_totals():
    data = run()
    data["jobs_complete"] = False
    result = timing.summarize_run(data)
    assert not result["timing_complete"]
    assert result["active_span_s"] is None
    assert result["runner_execution_s"] is None
    assert result["peak_active_jobs"] is None
    assert result["successful_governance_overlap_window_s"] is None


@pytest.mark.parametrize("bad", [None, "invalid", "2026-12-04T00:00:00", ts(5)])
def test_invalid_or_backwards_interval_never_becomes_zero(bad):
    data = run()
    data["jobs"][0]["completed_at"] = bad
    result = timing.summarize_run(data)
    assert result["runner_execution_s"] is None
    assert result["successful_governance_overlap_window_s"] is None


def test_skipped_jobs_are_excluded_but_missing_governance_stays_unknown():
    data = run()
    for j in data["jobs"]:
        j["conclusion"] = "skipped"
    report = timing.analyze(dataset(data))
    assert report["summary"]["pr_governance_observed"] == 0
    assert report["summary"]["successful_pr_overlap_window_median_s"] is None
    assert report["runs"][0]["active_span_s"] is None


def test_running_snapshot_does_not_claim_complete_execution_time():
    data = run()
    data["status"] = "in_progress"
    assert timing.summarize_run(data)["runner_execution_s"] is None


def test_reruns_retained_and_duplicate_attempt_rejected():
    first, second = run(), run()
    second["run_attempt"] = 2
    report = timing.analyze(dataset(first, second))
    assert report["summary"]["rerun_attempts"] == 1
    assert report["summary"]["run_ids_with_multiple_attempts"] == [10]
    with pytest.raises(ValueError, match="duplicate"):
        timing.analyze(dataset(first, first))


def test_push_not_in_pr_policy_denominator_and_tower_stratum_visible():
    data = run()
    data["event"] = "push"
    data["jobs"][2]["steps"] = [
        {
            "name": "Build and verify Tower tool contracts (offline)",
            "conclusion": "success",
        }
    ]
    report = timing.analyze(dataset(data))
    assert report["summary"]["pr_governance_observed"] == 0
    assert report["runs"][0]["tower_contract_tests_executed"]


def test_offline_cli_replays_dataset(tmp_path, capsys):
    path = tmp_path / "input.json"
    path.write_text(json.dumps(dataset(run())))
    assert timing.main(["--input", str(path)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["summary"]["sampled_runs"] == 1
    assert output["limitations"]


def test_invalid_schema_does_not_produce_pass():
    with pytest.raises(ValueError, match="expected"):
        timing.analyze({"runs": []})


def test_prior_attempt_metadata_is_not_confused_with_latest_attempt():
    first, second = run(), run()
    second["run_attempt"] = 2
    first["conclusion"] = "failure"
    first["jobs"][2]["conclusion"] = "failure"
    report = timing.analyze(dataset(first, second))
    assert report["summary"]["pr_governance_failed"] == 1
    assert report["summary"]["sampled_run_ids"] == 1
    assert report["runs"][0]["conclusion"] == "failure"
    assert report["runs"][1]["initial_wait_s"] is None


def test_stratified_overlap_summary_does_not_hide_tower_cost():
    short, long = run(), run()
    short["jobs"][2]["steps"] = [
        {"name": "Build and verify Tower tool contracts", "conclusion": "skipped"}
    ]
    long["id"] = 11
    long["jobs"][2]["completed_at"] = ts(160)
    long["jobs"][2]["steps"] = [
        {"name": "Build and verify Tower tool contracts", "conclusion": "success"}
    ]
    report = timing.analyze(dataset(short, long))
    assert report["pr_overlap_by_tower_execution"] == {
        "tower_executed": {"observations": 1, "median_s": 120},
        "tower_not_executed": {"observations": 1, "median_s": 60},
        "tower_unknown": {"observations": 0, "median_s": None},
    }


def test_governance_step_timing_distinguishes_skipped_and_missing():
    data = run()
    data["jobs"][2]["steps"] = [
        {
            "name": "guard roster",
            "conclusion": "success",
            "started_at": ts(20),
            "completed_at": ts(65),
        },
        {
            "name": "Tower",
            "conclusion": "skipped",
            "started_at": ts(65),
            "completed_at": ts(65),
        },
        {"name": "missing timestamps", "conclusion": "failure"},
    ]
    result = timing.summarize_run(data)
    assert result["governance_duration_s"] == 90
    assert [s["duration_s"] for s in result["governance_steps"]] == [45, None, None]


def test_bad_input_cli_exits_nonzero_without_claiming_baseline(tmp_path, capsys):
    path = tmp_path / "input.json"
    path.write_text('{"schema": "other", "runs": []}')
    with pytest.raises(SystemExit) as error:
        timing.main(["--input", str(path)])
    assert error.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "no complete baseline claimed" in captured.err


def test_empty_dataset_has_no_fake_median_or_failure_rate():
    report = timing.analyze(dataset())
    assert report["summary"]["sampled_runs"] == 0
    assert report["summary"]["successful_pr_overlap_window_median_s"] is None
    assert report["pr_overlap_by_tower_execution"]["tower_executed"]["median_s"] is None


def test_missing_tower_step_evidence_is_not_reported_as_skipped():
    report = timing.analyze(dataset(run()))
    assert report["runs"][0]["tower_contract_tests_executed"] is None
    assert report["pr_overlap_by_tower_execution"]["tower_unknown"]["observations"] == 1
    assert (
        report["pr_overlap_by_tower_execution"]["tower_not_executed"]["observations"]
        == 0
    )


def test_make_entrypoint_executes_offline_report(tmp_path):
    import os
    import subprocess
    import sys

    path = tmp_path / "dataset with spaces.json"
    path.write_text(json.dumps(dataset(run())))
    env = {**os.environ, "TIMING_INPUT": str(path)}
    result = subprocess.run(
        ["make", "--silent", "pipeline-timing", f"PY={sys.executable}"],
        cwd=MODULE.parents[2], env=env, check=False,
        text=True, capture_output=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["summary"]["sampled_runs"] == 1


def test_make_entrypoint_requires_explicit_input():
    import os
    import subprocess
    import sys

    env = {key: value for key, value in os.environ.items() if key != "TIMING_INPUT"}
    result = subprocess.run(
        ["make", "--silent", "pipeline-timing", f"PY={sys.executable}"],
        cwd=MODULE.parents[2], env=env, check=False,
        text=True, capture_output=True, timeout=15,
    )
    assert result.returncode != 0
    assert "Set TIMING_INPUT" in result.stderr
