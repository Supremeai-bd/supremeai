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
ROOTS = ("apps", "ops", "infra")  # বাংলা মন্তব্য (অডিট 2026-12-30): #2567 reorg-পরের আসল রুট — pricing-duplicates গার্ডের মতোই; আগের পথে স্ক্যানই হত না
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


ATTEMPT_RANGE_FILES = ['apps/core/api/routes/session_stream.py', 'apps/core/circles/centers/base.py', 'apps/core/deployment/production_deploy.py', 'apps/core/errors/error_remediation.py', 'apps/core/health/proactive_healer.py', 'apps/core/llm/llm_gateway/retry_failover.py', 'apps/core/providers/n8n/adapter.py', 'apps/core/resilience/retry_handler.py', 'apps/core/schema_validator.py', 'apps/core/scripts/devops/bug_prophet.py', 'apps/core/security/secret_vault.py', 'apps/core/self_benchmark.py', 'apps/core/services/auto_healer.py', 'apps/core/tools/knowledge_squeezer/knowledge_squeezer/engine.py', 'apps/core/tools/solution_synthesizer/tools/solution_synthesizer.py', 'apps/gateway/service/providers/adapters.py', 'ops/ci/cve_guard_common.py', 'ops/ci/federation_satellite_sync.py', 'ops/ci/gh_transport.py', 'ops/ci/infisical_loader.py', 'ops/ci/pr_auto_merge_freshness.py', 'ops/ci/pr_ci_runs.py', 'ops/ci/purge_stale_workflow_runs.py', 'ops/ci/render_canary.py', 'ops/ci/render_mesh_parity.py', 'ops/ci/render_trigger_deploy.py', 'ops/ci/satellite_ci_sentinel.py', 'ops/ci/sync_pr_queue_labels.py', 'ops/ci/tower_rpc_client.py', 'ops/ci/verdict_plane_gap_probe.py', 'ops/devops/refactor_wiz.py', 'ops/lib/smart_common.py', 'ops/maintenance/check_infisical_vault_synth.py', 'ops/tooling/evals/golden/run_eval.py']

WHILE_SLEEP_FILES = ['apps/browser/ghost_tower/login_helper.py', 'apps/browser/session_manager.py', 'apps/core/agents/infrastructure/performance_tuning_agent.py', 'apps/core/agents/internet_monitor_agent.py', 'apps/core/agents/runtime/agent_heartbeat.py', 'apps/core/agents/runtime/agent_supervisor.py', 'apps/core/api/routes/admin_dashboard/__init__.py', 'apps/core/api/routes/admin_dashboard/endpoints_ws.py', 'apps/core/api/routes/agent_workspace.py', 'apps/core/api/routes/approval_manager.py', 'apps/core/api/routes/mcp_tower.py', 'apps/core/api/routes/realtime_dashboard.py', 'apps/core/api/routes/service_topology.py', 'apps/core/api/routes/session_takeover.py', 'apps/core/api/routes/task.py', 'apps/core/api/routes/websocket_voice.py', 'apps/core/ecosystem/standalone_user.py', 'apps/core/execution/worker_service.py', 'apps/core/maintenance_pipeline.py', 'apps/core/orchestration/cloud_sandbox_orchestrator.py', 'apps/core/runs/api.py', 'apps/core/runs/graph_job_runner.py', 'apps/core/scheduled_task_sweep.py', 'apps/core/services/dynamic_ai/orchestrator.py', 'apps/core/services/worker/main.py', 'apps/core/startup/agents.py', 'apps/core/startup/usage_metrics_aggregator.py', 'apps/core/swarm_pubsub.py', 'apps/core/task_queue/task_queue_enhanced.py', 'apps/core/telemetry/system_telemetry.py', 'apps/core/tools/social/telegram_bot/runtime.py', 'apps/core/workers/precognitive_watcher.py', 'apps/core/workers/synaptic_dream.py', 'apps/core/zero_cost_architecture/zero_cost_learning.py', 'apps/core/zero_cost_architecture/zero_cost_queue.py', 'apps/gateway/metrics_exporter.py', 'apps/gateway/service/admin_squad_routes.py', 'apps/gateway/service/free_model_discovery.py', 'apps/gateway/service/web_engine_health.py', 'ops/agents/heartbeat_ping.py', 'ops/agents/mcp_tower_client.py', 'ops/ci/run_pytest_budgeted.py', 'ops/maintenance/backfill_memories_embeddings.py', 'ops/maintenance/reindex_ai_memory_embeddings.py']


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
            rel = p.relative_to(REPO_ROOT).as_posix()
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
