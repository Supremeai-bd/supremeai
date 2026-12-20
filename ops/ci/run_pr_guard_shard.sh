#!/usr/bin/env bash
# Shared PR guards shard entrypoint for both the full CI lane and priority retry.
# Keep all blocking checks from the matrix job here so retries cover the same job.
set -euo pipefail

pytest -n auto -q \
  core/tests/unit_light/test_source_discovery.py \
  gateway/tests/test_source_discovery_proxy.py \
  tests/test_ai_semantic_pr_verifier.py \
  tests/ci/test_workflow_annotation_summary.py \
  tests/unit/test_telemetry_event_bus_guard.py \
  tests/security/test_code_review_remediation_guards.py \
  tests/test_satellite_workflow_triggers.py \
  tests/test_tiny_brain_guard.py \
  tests/ci/test_owner_approval.py \
  tests/ci/test_owner_approval_reconcile.py \
  tests/ci/test_follower_drain_evidence.py \
  tests/ci/test_superseded_run_guard.py \
  tests/ci/test_heavy_battery_shards.py \
  tests/ci/test_llm_audit_nightly_wiring.py \
  tests/test_tiny_brain_service.py \
  tests/ci/test_render_deploy_attestation.py \
  tests/ci/test_deploy_environment_split.py \
  tests/test_web_engine_providers.py \
  tests/test_web_engine_health.py \
  tests/test_free_route_policy_tool.py \
  browser/tests/test_relay_session_state.py \
  browser/tests/test_relay_streaming.py \
  browser/tests/test_relay_kill_switch.py \
  gateway/tests/test_web_engine_stream.py \
  gateway/tests/test_injury_hysteresis.py \
  tests/test_web_surfaces_controls.py \
  core/tests/agents/test_agents_unified.py \
  tests/test_observability_telemetry_endpoint.py \
  tests/test_apply_cross_repo_patch.py \
  tests/ci/test_deploy_selfheal_wiring.py \
  tests/ci/test_pr_priority_queue.py \
  tests/ci/test_pr_queue_rank_sync.py \
  tests/ci/test_script_index_auto_regen.py \
  tests/ci/test_scripts_import_bootstrap.py \
  tests/ci/test_pr_pipeline_efficiency.py \
  tests/ci/test_pr_auto_merge_freshness.py \
  tests/ci/test_beneficial_recovery.py \
  tests/ci/test_writer_conflict_invariants.py

# These modules share a basename, so intentionally run them in a separate pytest process.
pytest -q scripts/ci/test_apply_cross_repo_patch.py tests/test_render_trigger_deploy_contract.py
python scripts/ops/wiring_atlas.py --check
python scripts/ci/import_time_ratchet.py
python -m pip install "schemathesis==4.35.2" --quiet
python scripts/ci/contract_fuzz_guard.py --check --max-time 30
