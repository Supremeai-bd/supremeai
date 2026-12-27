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
    assert {"push", "schedule", "workflow_dispatch", "repository_dispatch"} <= set(triggers)
    assert "pull_request" not in triggers
    assert main["concurrency"]["cancel-in-progress"] == "false"
    jobs = main["jobs"]
    assert {"cd-deploy", "cd-rollback", "mirror-sync", "warning-summary"} <= set(jobs)
    assert "ci-ops-sync" not in jobs and "ci-mirror-sync" not in jobs
    assert "ops-housekeeping" not in str(jobs["cd-deploy"].get("needs", []))
    assert "mirror-sync" not in str(jobs["cd-deploy"].get("needs", []))


def test_separate_ops_and_mirror_lanes_keep_their_triggers_and_callers() -> None:
    cases = {
        "ops-maintenance.yml": ("housekeeping", "_ci-ops-sync.yml", {"schedule", "workflow_dispatch"}),
        "unified-pipeline.yml": ("mirror-sync", "_ci-mirror-sync.yml", {"push", "schedule", "workflow_dispatch", "repository_dispatch"}),
    }
    for filename, (job_id, reusable, required_events) in cases.items():
        workflow = _load(filename)
        triggers = _trigger(workflow)
        assert required_events <= set(triggers)
        assert "pull_request" not in triggers
        assert workflow["jobs"][job_id]["uses"] == f"./.github/workflows/{reusable}"


def test_reusable_housekeeping_and_mirror_are_only_called_by_their_own_lane() -> None:
    for reusable, caller in (("_ci-ops-sync.yml", "ops-maintenance.yml"), ("_ci-mirror-sync.yml", "unified-pipeline.yml")):
        part = _load(reusable)
        assert set(_trigger(part)) == {"workflow_call"}
        assert "uses: ./.github/workflows/" + reusable in (WF / caller).read_text(encoding="utf-8")
        # বাংলা: env নিষেধ নয় — lane umbrella-র env-এর সাথে সমতা (nightly contract,
        # test_nightly_ops_split.test_parts_keep_the_umbrella_env_and_stay_short):
        # reusable নিজের env ঘোষণা করলে caller lane-এরটাই হতে হবে, নতুন মান নয়।
        assert part.get("env") in (None, _load(caller).get("env"))
        assert len((WF / reusable).read_text(encoding="utf-8").splitlines()) <= 800


def test_pr_ci_keeps_parallel_verification_security_and_edge_checks() -> None:
    pr = _load("ci-pr.yml")
    assert "pull_request" in _trigger(pr)
    jobs = pr["jobs"]
    assert {"checks", "tests", "codeql", "auto-merge"} <= set(jobs)
    assert "codeql" in jobs and "semgrep" in str(jobs["checks"].get("steps", []))
    assert "cancel-in-progress" in pr["concurrency"]
