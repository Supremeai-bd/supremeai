"""Workflow boundaries for the main deploy, PR CI, ops and mirror lanes."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"


def _load(name: str) -> dict:
    return yaml.load((WF / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def _trigger(doc: dict) -> dict:
    return doc.get("on", doc.get(True)) or {}


def test_main_deploy_umbrella_is_main_only_and_has_no_maintenance_callers() -> None:
    main = _load("unified-pipeline.yml")
    triggers = _trigger(main)
    assert {"push", "schedule", "workflow_dispatch"} <= set(triggers)
    assert "repository_dispatch" not in triggers
    assert "pull_request" not in triggers
    assert main["concurrency"]["cancel-in-progress"] == "false"
    jobs = main["jobs"]
    assert {"cd-deploy", "cd-rollback", "warning-summary"} <= set(jobs)
    assert "ci-ops-sync" not in jobs and "ci-mirror-sync" not in jobs
    assert "ops-housekeeping" not in str(jobs["cd-deploy"].get("needs", []))
    assert "mirror-sync" not in str(jobs["cd-deploy"].get("needs", []))


def test_separate_ops_and_mirror_lanes_keep_their_triggers_and_callers() -> None:
    cases = {
        "ops-housekeeping.yml": ("housekeeping", "_ci-ops-sync.yml", {"push", "schedule", "workflow_dispatch"}),
        "mirror-sync.yml": ("mirror-sync", "_ci-mirror-sync.yml", {"push", "schedule", "workflow_dispatch", "repository_dispatch"}),
    }
    for filename, (job_id, reusable, required_events) in cases.items():
        workflow = _load(filename)
        triggers = _trigger(workflow)
        assert required_events <= set(triggers)
        assert "pull_request" not in triggers
        assert workflow["jobs"][job_id]["uses"] == f"./.github/workflows/{reusable}"
        assert "warning-summary" in workflow["jobs"]
        assert workflow["jobs"]["warning-summary"]["needs"] == [job_id]
        assert workflow["jobs"]["warning-summary"]["continue-on-error"] == "true"
        assert workflow["jobs"]["warning-summary"]["if"] == "always()"
        assert "cancel-in-progress" in workflow["concurrency"] and workflow["concurrency"]["cancel-in-progress"] == "false"


def test_reusable_housekeeping_and_mirror_are_only_called_by_their_own_lane() -> None:
    for reusable, caller in (("_ci-ops-sync.yml", "ops-housekeeping.yml"), ("_ci-mirror-sync.yml", "mirror-sync.yml")):
        part = _load(reusable)
        assert set(_trigger(part)) == {"workflow_call"}
        assert "uses: ./.github/workflows/" + reusable in (WF / caller).read_text(encoding="utf-8")
        assert "env" not in part
        assert len((WF / reusable).read_text(encoding="utf-8").splitlines()) <= 800


def test_pr_ci_keeps_parallel_verification_security_and_edge_checks() -> None:
    pr = _load("ci-pr.yml")
    assert "pull_request" in _trigger(pr)
    jobs = pr["jobs"]
    assert {"checks", "tests", "codeql", "auto-merge"} <= set(jobs)
    assert "codeql" in jobs and "semgrep" in str(jobs["checks"].get("steps", []))
    assert "cancel-in-progress" in pr["concurrency"]
