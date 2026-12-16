"""Pin the main deploy DAG boundary: housekeeping and mirror work run independently."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"


def _workflow(name: str) -> dict:
    return yaml.load((WF / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def test_unified_deploy_dag_does_not_call_housekeeping_or_mirror() -> None:
    unified = _workflow("unified-pipeline.yml")
    jobs = unified["jobs"]
    assert "ci-ops-sync" not in jobs
    assert "ci-mirror-sync" not in jobs
    assert "cd-deploy" in jobs and "cd-rollback" in jobs
    assert unified["concurrency"]["cancel-in-progress"] == "false"


def test_housekeeping_has_independent_main_nightly_and_manual_lane() -> None:
    lane = _workflow("ops-housekeeping.yml")
    triggers = lane["on"]
    assert "push" in triggers and "schedule" in triggers and "workflow_dispatch" in triggers
    assert triggers["push"]["branches"] == ["main"]
    assert lane["jobs"]["housekeeping"]["uses"] == "./.github/workflows/_ci-ops-sync.yml"
    assert lane["jobs"]["housekeeping"]["with"]["rollback_service"] == "${{ inputs.rollback_service || '' }}"
    assert lane["concurrency"]["cancel-in-progress"] == "false"


def test_mirror_has_independent_push_schedule_dispatch_and_public_event_lane() -> None:
    lane = _workflow("mirror-sync.yml")
    triggers = lane["on"]
    assert "push" in triggers and "schedule" in triggers and "workflow_dispatch" in triggers
    assert triggers["repository_dispatch"]["types"] == ["public-main-push"]
    assert lane["jobs"]["mirror-sync"]["uses"] == "./.github/workflows/_ci-mirror-sync.yml"
    assert lane["jobs"]["mirror-sync"]["with"]["ai_knowledge_json"] == "${{ inputs.ai_knowledge_json || '' }}"
    assert lane["concurrency"]["cancel-in-progress"] == "false"


def test_deploy_requires_exact_sha_and_every_required_gate_success() -> None:
    main = _workflow("unified-pipeline.yml")
    resolver = main["jobs"]["resolve-execution-tier"]
    assert resolver["outputs"]["tested_sha"] == "${{ github.sha }}"
    deploy = main["jobs"]["cd-deploy"]
    condition = " ".join(str(deploy["if"]).split())
    assert "needs.resolve-execution-tier.result == 'success'" in condition
    assert "needs.resolve-execution-tier.outputs.tested_sha == github.sha" in condition
    for gate in ("fatal-gate", "syntax-and-governance-gate", "edge-gateway-gate"):
        assert gate in deploy["needs"]
        assert f"needs.{gate}.result == 'success'" in condition
    assert "verified_tree" not in condition
    assert "needs.fatal-gate.result != 'failure'" not in condition
    assert "cd-rollback" not in deploy["needs"]
    rollback = main["jobs"]["cd-rollback"]
    assert rollback["if"] == "github.event_name == 'workflow_dispatch' && inputs.rollback_service != 'none'"


def test_pr_ci_keeps_parallel_verification_security_and_edge_checks() -> None:
    pr = _workflow("ci-pr.yml")
    assert "pull_request" in pr["on"]
    jobs = pr["jobs"]
    assert {"checks", "tests", "codeql", "auto-merge"} <= set(jobs)
    assert "cancel-in-progress" in pr["concurrency"]
