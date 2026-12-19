"""#2226 C3 (R1): নতুন hand-rolled retry loop আটকানোর ratchet guard.

বাংলা মন্তব্য: documented SSOT `core.resilience.retry_handler` (টেস্টেড) বর্তমানে
০ prod importer — তাই ৮৩–১১৯ ফাইলের হাতে-লেখা retry এখনই migration করা যায় না
(প্রতিটি characterization ছাড়া)। এই ratchet অবশিষ্টাংশ বন্ধ করে: snapshot-এর বাইরে
কোনো নতুন prod ফাইল hand-rolled retry লুপ যোগ করলে CI fail হবে — নতুন কোডে
`core.resilience.retry_handler` ব্যবহার করতে হবে (#2230/#2226 C3 R1 সিদ্ধান্ত)।

নিয়ম:
  * ATTEMPT_RANGE_FILES: `for attempt in range(...)` পরিবারের ফাইল (retry-counter)।
  * WHILE_SLEEP_FILES: `while True:` + `time/asyncio.sleep` একসাথে (backoff-loop proxy)।
  * snapshot সঙ্গে exact-match: নতুন ফাইল = fail (retry_handler ব্যবহার করো);
    মুছে ফেলা হলেও fail — snapshot ইচ্ছাকৃতভাবে shrink করতে হবে (ratchet hygiene)।
  * কোনো test/docs ফাইল গণনা হয় না।
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ROOTS = ("core", "gateway", "browser", "infrastructure", "scripts")
EXCLUDE_PARTS = {
    "tests", "test", "docs", "__pycache__", "node_modules", ".venv", "venv",
    "dist", "build", ".git", "examples",
}
RE_ATTEMPT = re.compile(r"for\s+(?:attempt|_attempt|tries|try_i|attempt_i|_attempt_i)\s+in\s+range\(")
RE_SLEEP = re.compile(r"(?:time|asyncio)\.sleep\(")
RE_WHILE_TRUE = re.compile(r"while\s+True\s*:")


def _read_text(path: Path) -> str | None:
    """Unreadable files should not make the retry-loop inventory crash."""
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        # Skip filesystem failures without hiding unrelated programming errors.
        return None


ATTEMPT_RANGE_FILES = ['core/api/routes/session_stream.py', 'core/circles/centers/base.py', 'core/deployment/production_deploy.py', 'core/errors/error_remediation.py', 'core/health/proactive_healer.py', 'core/providers/n8n/adapter.py', 'core/resilience/retry_handler.py', 'core/schema_validator.py', 'core/scripts/devops/bug_prophet.py', 'core/security/secret_vault.py', 'core/self_benchmark.py', 'core/services/auto_healer.py', 'core/tools/knowledge_squeezer/knowledge_squeezer/engine.py', 'core/tools/solution_synthesizer/tools/solution_synthesizer.py', 'gateway/service/providers/adapters.py', 'scripts/ci/cve_guard_common.py', 'scripts/ci/federation_satellite_sync.py', 'scripts/ci/gh_transport.py', 'scripts/ci/heal_generated_conflicts.py', 'scripts/ci/infisical_loader.py', 'scripts/ci/pr_auto_merge_freshness.py', 'scripts/ci/pr_ci_runs.py', 'scripts/ci/purge_stale_workflow_runs.py', 'scripts/ci/render_canary.py', 'scripts/ci/render_mesh_parity.py', 'scripts/ci/render_trigger_deploy.py', 'scripts/ci/satellite_ci_sentinel.py', 'scripts/ci/sync_pr_queue_labels.py', 'scripts/ci/tower_rpc_client.py', 'scripts/ci/verdict_plane_gap_probe.py', 'scripts/devops/refactor_wiz.py', 'scripts/lib/smart_common.py', 'scripts/maintenance/check_infisical_vault_synth.py']

WHILE_SLEEP_FILES = ['browser/ghost_tower/login_helper.py', 'browser/session_manager.py', 'core/agents/runtime/agent_heartbeat.py', 'core/agents/runtime/agent_supervisor.py', 'core/agents/infrastructure/performance_tuning_agent.py', 'core/agents/internet_monitor_agent.py', 'core/api/routes/admin_dashboard/__init__.py', 'core/api/routes/admin_dashboard/endpoints_ws.py', 'core/api/routes/agent_workspace.py', 'core/api/routes/approval_manager.py', 'core/api/routes/mcp_tower.py', 'core/api/routes/realtime_dashboard.py', 'core/api/routes/service_topology.py', 'core/api/routes/session_takeover.py', 'core/api/routes/task.py', 'core/api/routes/websocket_voice.py', 'core/ecosystem/standalone_user.py', 'core/maintenance_pipeline.py', 'core/orchestration/cloud_sandbox_orchestrator.py', 'core/runs/api.py', 'core/runs/graph_job_runner.py', 'core/scheduled_task_sweep.py', 'core/services/dynamic_ai/orchestrator.py', 'core/services/worker/main.py', 'core/startup/agents.py', 'core/startup/usage_metrics_aggregator.py', 'core/swarm_pubsub.py', 'core/task_queue/task_queue_enhanced.py', 'core/telemetry/system_telemetry.py', 'core/tools/social/telegram_bot/runtime.py', 'core/worker_service.py', 'core/workers/precognitive_watcher.py', 'core/workers/synaptic_dream.py', 'core/zero_cost_architecture/zero_cost_learning.py', 'core/zero_cost_architecture/zero_cost_queue.py', 'gateway/metrics_exporter.py', 'gateway/service/admin_squad_routes.py', 'gateway/service/free_model_discovery.py', 'gateway/service/web_engine_health.py', 'scripts/agents/heartbeat_ping.py', 'scripts/agents/mcp_tower_client.py', 'scripts/ci/run_pytest_budgeted.py', 'scripts/maintenance/reindex_ai_memory_embeddings.py']


def _scan() -> tuple[list[str], list[str]]:
    attempt: list[str] = []
    while_sleep: list[str] = []
    for root in ROOTS:
        base = REPO_ROOT / root
        if not base.is_dir():
            continue
        for p in base.rglob("*.py"):
            if set(p.parts) & EXCLUDE_PARTS:
                continue
            text = _read_text(p)
            if text is None:
                continue
            rel = str(p.relative_to(REPO_ROOT))
            if RE_ATTEMPT.search(text):
                attempt.append(rel)
            elif RE_WHILE_TRUE.search(text) and RE_SLEEP.search(text):
                while_sleep.append(rel)
    return sorted(attempt), sorted(while_sleep)


def test_no_new_handrolled_retry_loops() -> None:
    """snapshot-এর বাইরে নতুন hand-rolled retry ফাইল থাকলে fail — SSOT হলো retry_handler."""
    attempt, while_sleep = _scan()
    new_attempt = sorted(set(attempt) - set(ATTEMPT_RANGE_FILES))
    new_while = sorted(set(while_sleep) - set(WHILE_SLEEP_FILES))
    gone_attempt = sorted(set(ATTEMPT_RANGE_FILES) - set(attempt))
    gone_while = sorted(set(WHILE_SLEEP_FILES) - set(while_sleep))
    problems = []
    if new_attempt:
        problems.append(
            "নতুন `for attempt in range` retry-loop ফাইল: "
            + ", ".join(new_attempt)
            + " → core.resilience.retry_handler ব্যবহার করো (#2226 C3 R1)"
        )
    if new_while:
        problems.append(
            "নতুন `while True` + sleep backoff-loop ফাইল: "
            + ", ".join(new_while)
            + " → core.resilience.retry_handler ব্যবহার করো (#2226 C3 R1)"
        )
    if gone_attempt or gone_while:
        problems.append(
            "retry-loop মুছে ফেলা হয়েছে — snapshot deliberately shrink করো: "
            + ", ".join(gone_attempt + gone_while)
        )
    assert not problems, "\n".join(problems)


if __name__ == "__main__":
    test_no_new_handrolled_retry_loops()
    print(f"ratchet OK: attempt-range={len(ATTEMPT_RANGE_FILES)} while+sleep={len(WHILE_SLEEP_FILES)}")
