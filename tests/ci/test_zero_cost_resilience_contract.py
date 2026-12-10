"""বাস্তব in-process worker দিয়ে zero-cost forwarding ও fallback চুক্তি।"""
from __future__ import annotations

import pytest

from core.zero_cost_architecture import zero_cost_patch_phase1_4 as zc

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def orchestrator(monkeypatch):
    cfg = zc.ZeroCostConfig(LEARNING_ENABLED=False, GRACEFUL_SHUTDOWN_TIMEOUT=1.0)
    orch = zc.ZeroCostOrchestrator(cfg)
    # বাংলা: failure regression test দ্রুত রাখতে retries শূন্য; worker আসলই থাকে।
    enqueue = orch.queue.enqueue

    async def without_retries(*args, **kwargs):
        return await enqueue(*args, max_retries=0, **kwargs)

    monkeypatch.setattr(orch.queue, "enqueue", without_retries)
    await orch.initialize()
    try:
        yield orch
    finally:
        await orch.shutdown()


async def test_real_worker_preserves_normal_and_queue_reserved_keywords(orchestrator):
    async def work(value, *, task_id, metadata, max_retries):
        return value, task_id, metadata, max_retries

    assert await orchestrator.execute_with_resilience(
        work, "hello", task_id="task", metadata={"owner": "a"}, max_retries=7
    ) == ("hello", "task", {"owner": "a"}, 7)


async def test_circuit_open_and_failure_fallbacks_receive_original_arguments(orchestrator):
    async def work(value):
        raise ValueError("worker error")

    async def fallback(value):
        return f"fallback:{value}"

    assert await orchestrator.execute_with_resilience(work, "failed", fallback=fallback) == "fallback:failed"
    orchestrator.get_circuit_breaker("blocked").force_open()
    assert await orchestrator.execute_with_resilience(
        work, "open", circuit_breaker="blocked", fallback=fallback
    ) == "fallback:open"


async def test_fallback_failure_keeps_original_task_failure(orchestrator):
    async def work():
        raise ValueError("original error")

    async def fallback():
        raise RuntimeError("fallback error")

    with pytest.raises(zc.TaskFailedError, match="original error"):
        await orchestrator.execute_with_resilience(work, fallback=fallback)


async def test_queue_admission_failure_uses_fallback_with_original_arguments(
    orchestrator, monkeypatch
):
    async def queue_full(*_args, **_kwargs):
        raise zc.QueueFullError("queue at capacity")

    monkeypatch.setattr(orchestrator.queue, "enqueue", queue_full)
    orchestrator.learning_engine._enabled = True
    seen = []

    async def work(task_name, *, attempt):
        return task_name, attempt

    async def fallback(task_name, *, attempt):
        seen.append((task_name, attempt))
        return "degraded-result"

    result = await orchestrator.execute_with_resilience(
        work, "monitor", attempt=3, fallback=fallback
    )

    assert result == "degraded-result"
    assert seen == [("monitor", 3)]
    assert "task_error" in orchestrator.learning_engine._metric_samples
    assert "task_success" not in orchestrator.learning_engine._metric_samples


async def test_queue_full_fallback_failure_preserves_queue_error(orchestrator, monkeypatch):
    async def enqueue_full(*_args, **_kwargs):
        raise zc.QueueFullError("queue at capacity")

    async def work():
        return "unused"

    async def fallback():
        raise RuntimeError("fallback failed")

    monkeypatch.setattr(orchestrator.queue, "enqueue", enqueue_full)
    with pytest.raises(zc.QueueFullError, match="queue at capacity"):
        await orchestrator.execute_with_resilience(work, fallback=fallback)


async def test_decorator_forwards_reserved_names_and_fallback(orchestrator, monkeypatch):
    monkeypatch.setattr(zc, "get_orchestrator", lambda: orchestrator)
    called = []

    async def fallback(prompt, *, priority):
        called.append((prompt, priority))
        return "degraded"

    @zc.resilient_execute(circuit_breaker="blocked", fallback=fallback)
    async def work(prompt, *, priority):
        return f"{prompt}:{priority}"

    assert await work("test", priority="payload") == "test:payload"
    orchestrator.get_circuit_breaker("blocked").force_open()
    assert await work("test", priority="payload") == "degraded"
    assert called == [("test", "payload")]


async def test_swarm_forwards_user_and_constructs_callable_fallback(orchestrator, monkeypatch):
    from core.zero_cost_architecture import swarm_orchestrator_integration as swarm
    from models.shared_workspace import SharedWorkspace

    class Original:
        async def execute_task(self, prompt, user_id):
            workspace = SharedWorkspace(task_id="original", original_prompt=prompt)
            workspace.work_product["owner"] = user_id
            return swarm.ExecutionResult(task_id="original", status="completed", workspace=workspace)

    monkeypatch.setattr(swarm, "SwarmOrchestrator", Original)
    monkeypatch.setattr(swarm, "get_orchestrator", lambda: orchestrator)
    adapter = swarm.ZeroCostSwarmOrchestrator()
    result = await adapter.execute_task("hello", "user-a")
    assert result.status == "completed"
    assert result.workspace.work_product["owner"] == "user-a"

    orchestrator.get_circuit_breaker("swarm_main").force_open()
    degraded = await adapter.execute_task("other", "user-b")
    assert degraded.status == "degraded"
    assert degraded.workspace.original_prompt == "other"
    assert degraded.errors == ["Executed in fallback mode"]
    assert adapter._metrics.tasks_successful == 1
    assert adapter._metrics.tasks_failed == 1
    assert adapter._recent_tasks[-1]["status"] == "failed"
