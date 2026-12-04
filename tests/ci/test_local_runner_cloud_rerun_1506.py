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
    job = JOBS["local-failure-cloud-rerun"]
    assert job["needs"] == ["render-heavy-gate"]
    cond = job["if"]
    assert "always()" in cond
    assert "needs.render-heavy-gate.result == 'failure'" in cond
    assert "refs/heads/main" in cond
    # a force_cloud run can never dispatch another one
    assert "!inputs.force_cloud" in cond
    assert "pull_request" not in cond
    assert job["permissions"] == {"actions": "write"}
    assert job["timeout-minutes"] <= 5
    run = "\n".join(s.get("run", "") for s in job["steps"])
    assert "gh workflow run unified-pipeline.yml" in run
    assert "-f force_cloud=true" in run
    assert "--ref main" in run


def test_local_job_surfaces_failing_tests():
    steps = JOBS["render-heavy-gate"]["steps"]
    runs = "\n".join(s.get("run", "") for s in steps)
    assert "--junitxml=ci-reports/local-tier1.xml" in runs
    assert "--junitxml=ci-reports/local-tier2.xml" in runs
    ann = next(s for s in steps if s.get("name") == "Surface local test failures as annotations")
    assert ann["if"] == "failure()"
    assert ann["shell"] == "python"
    assert "ci-reports/local-tier*.xml" in ann["run"]
    assert "::error" in ann["run"]


def test_pull_requests_still_never_use_the_personal_runner():
    # বাংলা: PR-এর কোড ব্যক্তিগত PC-তে চালানো হয় না (নিরাপত্তা) — এই পরিবর্তনে তা অক্ষত।
    gate = JOBS["render-heavy-gate"]["if"]
    assert "github.ref == 'refs/heads/main'" in gate
    assert "pull_request" not in gate
