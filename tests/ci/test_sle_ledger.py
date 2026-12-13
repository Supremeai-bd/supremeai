from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import sle_ledger as s  # noqa: E402


def test_executed_job_minimum_one_minute_and_sle():
    r = s.job_receipt(
        {"id": 1, "name": "fast", "status": "completed", "conclusion": "success",
         "started_at": "2026-12-13T00:00:00Z", "completed_at": "2026-12-13T00:00:05Z",
         "labels": ["ubuntu-24.04"]},
        repo_visibility="private",
    )
    assert r["executed"] is True
    assert r["billable_minutes"] == 1
    assert r["sle"] == 1.0


def test_skipped_job_is_zero():
    r = s.job_receipt(
        {"id": 2, "name": "skip", "status": "completed", "conclusion": "skipped",
         "started_at": "2026-12-13T00:00:00Z", "completed_at": "2026-12-13T00:00:00Z",
         "labels": ["ubuntu-24.04"]},
        repo_visibility="private",
    )
    assert r["executed"] is False
    assert r["sle"] == 0.0


def test_self_hosted_is_zero_sle():
    r = s.job_receipt(
        {"id": 3, "name": "local", "status": "completed", "conclusion": "success",
         "started_at": "2026-12-13T00:00:00Z", "completed_at": "2026-12-13T00:10:00Z",
         "labels": ["self-hosted", "linux"]},
        repo_visibility="private",
    )
    assert r["self_hosted"] is True
    assert r["sle"] == 0.0
    assert r["billable_minutes"] == 10


def test_public_visibility_is_zero_sle():
    r = s.job_receipt(
        {"id": 4, "name": "pub", "status": "completed", "conclusion": "success",
         "started_at": "2026-12-13T00:00:00Z", "completed_at": "2026-12-13T00:03:10Z",
         "labels": ["ubuntu-24.04"]},
        repo_visibility="public",
    )
    assert r["sle"] == 0.0
    assert r["billable_minutes"] == 4


def test_summary_aggregates():
    jobs = [
        {"id": 1, "name": "a", "status": "completed", "conclusion": "success",
         "started_at": "2026-12-13T00:00:00Z", "completed_at": "2026-12-13T00:01:01Z",
         "labels": ["ubuntu-24.04"]},
        {"id": 2, "name": "b", "status": "completed", "conclusion": "skipped",
         "started_at": "2026-12-13T00:00:00Z", "completed_at": "2026-12-13T00:00:00Z",
         "labels": ["ubuntu-24.04"]},
    ]
    rep = s.summarize(jobs, repo_visibility="private")
    assert rep["executed_jobs"] == 1
    assert rep["billable_minutes_total"] == 2
    assert rep["sle_total"] == 2.0
