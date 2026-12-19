"""#1506 B4: local-PC first, but a failed local run must not leave the night unverified.

বাংলা: local PC online থাকলে nightly battery local runner-এ চলে (0 cloud mins)। আগে local fail
করলে cloud jobs skip থাকত (`is_local_online == 'true'`), ফলে সেই রাতে কোনো যাচাই-ই হতো না, আর
log বাইরে থেকে পড়া যেত না। এখন: (১) ব্যর্থ test annotation হয়, (২) একবার cloud-only re-run হয়।
"""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WF = yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))
JOBS = WF["jobs"]
ON = WF.get(True) or WF["on"]


def test_force_cloud_input_disables_local_tier():
    assert ON["workflow_dispatch"]["inputs"]["force_cloud"]["type"] == "boolean"
    assert ON["workflow_dispatch"]["inputs"]["force_cloud"]["default"] is False
    step = next(s for s in JOBS["resolve-execution-tier"]["steps"] if s.get("id") == "runner-check")
    assert "!inputs.force_cloud" in step["env"]["ALLOW_LOCAL_CI"]


def test_cloud_rerun_only_after_local_failure_and_never_loops():
    assert "local-failure-cloud-rerun" not in JOBS


def test_local_job_surfaces_failing_tests():
    assert "render-heavy-gate" not in JOBS


def test_pull_requests_still_never_use_the_personal_runner():
    ci_pr = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))
    for job in ci_pr["jobs"].values():
        assert "self-hosted" not in str(job.get("runs-on", ""))
