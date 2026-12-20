"""P2 large-file split: zero_cost_patch_phase1_4 stays a compatibility facade.

বাংলা মন্তব্য: ২,২৯৪ লাইনের মডিউল ফেজ-ভিত্তিক ৫টি মডিউলে ভাগ হয়েছে। পুরনো import path-এর
প্রতিটি নাম এখনো পাওয়া যায় এবং নতুন মডিউলের *একই* অবজেক্ট (copy নয়) — তাই isinstance,
except-ধরা আর enum তুলনা আগের মতো চলে, আর orchestrator একই config singleton দেখে।
"""

from __future__ import annotations

import importlib

import pytest

import core.zero_cost_architecture.zero_cost_patch_phase1_4 as facade

PHASES = {
    "zero_cost_config": ["ZeroCostConfig", "get_zero_cost_config"],
    "zero_cost_queue": [
        "InProcessAsyncQueue", "PatchQueuePriority", "TaskPriority", "TaskStatus", "QueuedTask",
        "QueueMetrics", "QueueFullError", "TaskTimeoutError", "TaskFailedError", "TaskCancelledError",
    ],
    "zero_cost_redis": ["UpstashRedisClient"],
    "zero_cost_breaker": [
        "AdaptiveCircuitBreaker", "AdaptiveCircuitBreakerState", "BreakerMetrics", "CircuitBreakerOpenError",
    ],
    "zero_cost_learning": ["PerformanceLearningEngine", "LearnedParameter"],
}
CASES = [(module, name) for module, names in PHASES.items() for name in names]


@pytest.mark.parametrize(("module", "name"), CASES)
def test_facade_reexports_the_same_object(module, name):
    phase = importlib.import_module(f"core.zero_cost_architecture.{module}")
    assert getattr(facade, name) is getattr(phase, name)


def test_public_surface_unchanged():
    expected = {
        "ZeroCostConfig", "get_zero_cost_config", "InProcessAsyncQueue", "PatchQueuePriority",
        "TaskPriority", "TaskStatus", "QueuedTask", "QueueFullError", "TaskTimeoutError",
        "TaskFailedError", "TaskCancelledError", "UpstashRedisClient", "AdaptiveCircuitBreaker",
        "AdaptiveCircuitBreakerState", "BreakerMetrics", "PerformanceLearningEngine",
        "LearnedParameter", "ZeroCostOrchestrator", "get_orchestrator", "lifespan_manager",
        "resilient_execute", "generate_correlation_id", "sanitize_for_logging",
        "measure_coroutine_performance", "CircuitBreakerOpenError",
    }
    assert set(facade.__all__) == expected
    for name in expected:
        assert hasattr(facade, name), name


def test_task_status_is_still_the_canonical_enum():
    from core.contracts.canonical import TaskStatus

    assert facade.TaskStatus is TaskStatus


def test_phases_share_one_config_singleton(monkeypatch):
    import core.zero_cost_architecture.zero_cost_config as config

    monkeypatch.setattr(config, "_zero_cost_config", None)
    first = facade.get_zero_cost_config()
    assert config.get_zero_cost_config() is first
    assert facade.InProcessAsyncQueue().config is first


def test_phase_modules_do_not_import_the_facade():
    """Phase modules depend only on zero_cost_config — never back on the facade (no cycle)."""
    from pathlib import Path

    root = Path(facade.__file__).parent
    for module in PHASES:
        source = (root / f"{module}.py").read_text(encoding="utf-8")
        assert "zero_cost_patch_phase1_4 import" not in source, module
