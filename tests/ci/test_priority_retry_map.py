"""Priority-retry mapping (roadmap Plan A2) — offline পরীক্ষা।

লক করা গুণ: ম্যাপিং (ব্যাটারি/গার্ড), অজানা=fallback, prior-run নির্বাচনের
নীতিমতে ফিল্টার (completed+non-cancelled+ভিন্ন SHA), ambiguity=None,
failed job সংগ্রহের নির্দিষ্ট ক্রম, এবং detail_text fail-closed।
"""

from __future__ import annotations

from scripts.ci.priority_retry_map import (
    failed_job_names,
    map_jobs_to_commands,
    select_prior_run,
)
from scripts.ci.priority_retry_stage import detail_text, main as stage_main


def test_map_jobs_to_commands_known_and_unknown():
    commands, unmapped = map_jobs_to_commands([
        "PR Tests (Tier 2 battery) (battery)",
        "PR Tests (Tier 2 battery) (guards)",
        "PR CodeQL (python)",
    ])
    assert unmapped == ["PR CodeQL (python)"]  # অজানা → fallback
    # ব্যাটারি (১টি কমান্ড) + গার্ড (২টি) = মোট ৩টি; সব static argv
    assert len(commands) == 3
    assert commands[0][0] == "python3" and any("run_pytest_budgeted.py" in part for part in commands[0])
    # সুনির্দিষ্ট ক্রম (sorted set) — পুনরাবৃত্তি নেই
    commands2, unmapped2 = map_jobs_to_commands([
        "PR Tests (Tier 2 battery) (guards)",
        "PR Tests (Tier 2 battery) (guards)",
    ])
    assert unmapped2 == [] and len(commands2) == 2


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
    # cancelled (id2) ও current-sha (id3) ও incomplete (id4) কখনো নয়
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


def test_stage_discover_and_run_modes_are_safe(tmp_path, monkeypatch):
    """fallback-নিরাপত্তা: API ছাড়া discover = খালি তালিকা, exit 0; খালি run-mapped = exit 0।"""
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
