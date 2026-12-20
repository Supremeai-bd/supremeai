# ============================================================================
# SupremeAI Zero-Cost Architecture Patch (Phase 1-4)
# ============================================================================
# বাংলা: শূন্য-খরচের আর্কিটেকচার প্যাচ — In-Process Async Queue + Upstash Redis
#
# PHASE BREAKDOWN:
# Phase 1: In-Process Async Queue System (Zero-Cost Task Execution)
# Phase 2: Upstash Redis Integration (Distributed Coordination - Free Tier)
# Phase 3: Self-Healing Adaptive Circuit Breaker (Auto-Recovery)
# Phase 4: Performance Learning Engine (Auto-Tuning & Evolution)
#
# COST ANALYSIS:
# - Render Free Tier: $0/month (1 instance, 512MB RAM)
# - Upstash Redis Free Tier: $0/month (10K requests/day)
# - Total Infrastructure Cost: $0/month ✅
#
# ANTI-PATTERNS AVOIDED:
# ❌ No Celery/RQ worker processes (saves memory/CPU)
# ❌ No paid Redis instances (uses free tier smartly)
# ❌ No hardcoded thresholds (all dynamic/configurable)
# ❌ No synchronous blocking calls (fully async)
# ❌ No global state mutations (proper isolation)
#
# Author: SuperAI Transformation Engine
# Version: 2.0.0-zero-cost
# Compatible: SupremeAI Backend v2.x
# ============================================================================

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from functools import wraps
from typing import (
    Any,
    TypeVar,
)

from core.monitoring.logging_config import logger

# বাংলা মন্তব্য (P2 large-file split): ২,২৯৪ লাইনের এই ফাইল ফেজ-ভিত্তিক মডিউলে ভাগ হয়েছে।
# এখানে থাকে শুধু ZeroCostOrchestrator + integration helper; বাকি সব নাম re-export, তাই
# `from ...zero_cost_patch_phase1_4 import X` আগের মতোই চলে।
from core.zero_cost_architecture.zero_cost_breaker import (
    AdaptiveCircuitBreaker,
    AdaptiveCircuitBreakerState,
    BreakerMetrics,
    CircuitBreakerOpenError,
)
from core.zero_cost_architecture.zero_cost_config import (
    ZeroCostConfig,
    get_zero_cost_config,
)
from core.zero_cost_architecture.zero_cost_learning import (
    LearnedParameter,
    PerformanceLearningEngine,
)
from core.zero_cost_architecture.zero_cost_queue import (
    InProcessAsyncQueue,
    PatchQueuePriority,
    QueuedTask,
    QueueFullError,
    QueueMetrics,  # noqa: F401 — re-export (imported by callers, not in __all__)
    TaskCancelledError,
    TaskFailedError,
    TaskPriority,
    TaskStatus,
    TaskTimeoutError,
)
from core.zero_cost_architecture.zero_cost_redis import UpstashRedisClient

# ============================================================================
# INTEGRATION LAYER: Unified Zero-Cost Orchestrator
# ============================================================================


class ZeroCostOrchestrator:
    """
    Unified orchestrator combining all zero-cost components.

    বাংলা: সব zero-cost component একসাথে coordinate করে।
    Single entry point for production-ready task orchestration.

    ARCHITECTURE:
    ┌─────────────────────────────────────────────┐
    │           ZeroCostOrchestrator               │
    │  ┌───────────┐  ┌────────────────────────┐  │
    │  │   Queue   │  │  Upstash Redis Client  │  │
    │  │ (In-Proc) │  │  (Coordination Only)   │  │
    │  └─────┬─────┘  └───────────┬────────────┘  │
    │        │                    │               │
    │  ┌─────▼────────────────────▼──────────┐    │
    │  │     Adaptive Circuit Breakers       │    │
    │  │  (Self-Healing, Auto-Recovery)      │    │
    │  └────────────────┬───────────────────┘    │
    │                   │                         │
    │  ┌────────────────▼───────────────────┐    │
    │  │     Performance Learning Engine    │    │
    │  │  (Auto-Tuning, Optimization)       │    │
    │  └───────────────────────────────────┘    │
    └─────────────────────────────────────────────┘

    COST: $0/month ✅
    """

    def __init__(self, config: ZeroCostConfig | None = None):
        self.config = config or get_zero_cost_config()

        # Initialize components
        self.queue = InProcessAsyncQueue(config)
        self.redis = UpstashRedisClient(config)
        self.learning_engine = PerformanceLearningEngine(config)

        # Circuit breaker registry
        self._circuit_breakers: dict[str, AdaptiveCircuitBreaker] = {}

        # State tracking
        self._initialized: bool = False
        self._start_time: float | None = None

        logger.info("ZeroCostOrchestrator initialized")

    @property
    def circuit_breakers(self) -> dict[str, AdaptiveCircuitBreaker]:
        """Public read view of the breaker registry (issue #1830).

        /zero-cost/metrics iterates this registry; it previously referenced a
        nonexistent public attribute → AttributeError → 500.
        """
        return self._circuit_breakers

    async def initialize(self) -> None:
        """
        Initialize all components.

        Call once at application startup.
        """
        if self._initialized:
            logger.warning("Orchestrator already initialized")
            return

        self._start_time = time.monotonic()

        # Start queue worker
        await self.queue.start()

        # Start learning engine
        await self.learning_engine.start()

        # Verify Redis connectivity
        redis_health = await self.redis.health_check()
        if redis_health.get("connected"):
            logger.info(f"Redis connected (latency: {redis_health['latency_ms']}ms)")
        else:
            logger.warning(f"Redis unavailable: {redis_health.get('status')}")

        self._initialized = True
        logger.info("ZeroCostOrchestrator fully initialized")

    async def shutdown(self) -> None:
        """
        Graceful shutdown of all components.

        Call once at application shutdown.
        """
        logger.info("Initiating ZeroCostOrchestrator shutdown...")

        # Stop learning engine first
        await self.learning_engine.stop()

        # Stop queue (waits for running tasks)
        await self.queue.stop(timeout=self.config.GRACEFUL_SHUTDOWN_TIMEOUT)

        # Close Redis connection
        await self.redis.close()

        self._initialized = False
        uptime = time.monotonic() - (self._start_time or 0)
        logger.info(f"ZeroCostOrchestrator shutdown complete (uptime: {uptime:.1f}s)")

    def get_circuit_breaker(self, name: str, **kwargs) -> AdaptiveCircuitBreaker:
        """
        Get or create a circuit breaker by name.

        Args:
            name: Unique identifier for the circuit breaker
            **kwargs: Override default configuration

        Returns:
            AdaptiveCircuitBreaker instance
        """
        if name not in self._circuit_breakers:
            self._circuit_breakers[name] = AdaptiveCircuitBreaker(
                name=name, config=self.config, **kwargs
            )
        return self._circuit_breakers[name]

    async def execute_with_resilience(
        self,
        coro_func: Callable[..., Awaitable[T]],
        *args,
        circuit_breaker: str | None = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        timeout: float | None = None,
        fallback: Callable[..., Awaitable[T]] | None = None,
        **kwargs,
    ) -> T:
        """
        Execute a task with full resilience wrapper.

        Combines:
        - Circuit breaker protection
        - Queue-based execution
        - Timeout handling
        - Fallback support
        - Metrics recording

        Args:
            coro_func: Async function to execute
            *args: Function arguments
            circuit_breaker: Name of circuit breaker to use
            priority: Task priority
            timeout: Task-specific timeout
            fallback: Fallback function on failure
            **kwargs: Function keyword arguments

        Returns:
            Task result

        Raises:
            TaskFailedError: If task fails and no fallback
        """
        task_start = time.monotonic()

        # Get circuit breaker if specified
        breaker = None
        if circuit_breaker:
            breaker = self.get_circuit_breaker(circuit_breaker)

        # Check circuit breaker
        if breaker:
            can_proceed = await breaker.acquire()
            if not can_proceed:
                if fallback:
                    logger.info(f"Circuit '{circuit_breaker}' open, using fallback")
                    return await fallback(*args, **kwargs)
                raise CircuitBreakerOpenError(circuit_breaker, breaker.state)

        try:
            # বাংলা: callback-এর kwargs queue-এর priority/task_id/timeout-এর সাথে
            # সংঘর্ষ করতে পারে; closure দিয়ে আসল signature অক্ষত রাখি।
            async def invoke() -> T:
                return await coro_func(*args, **kwargs)

            task_id = await self.queue.enqueue(
                invoke,
                priority=priority,
                timeout=timeout,
            )

            # Wait for result
            result = await self.queue.get_result(task_id, timeout=timeout)

            # Record success
            if breaker:
                duration_ms = (time.monotonic() - task_start) * 1000
                await breaker.record_success(response_time_ms=duration_ms)

            # Record metrics for learning
            await self.learning_engine.record_metric("task_success", 1)
            await self.learning_engine.record_metric("task_duration", time.monotonic() - task_start)

            return result

        except TaskFailedError as e:
            # Record failure
            if breaker:
                await breaker.record_failure(error=e)

            await self.learning_engine.record_metric("task_failure", 1)

            # Try fallback
            if fallback:
                logger.info(f"Task failed, using fallback: {e}")
                try:
                    return await fallback(*args, **kwargs)
                except Exception as fallback_error:
                    logger.error(f"Fallback also failed: {fallback_error}")

            raise

        except Exception as e:
            # Queue saturation is distinct from a worker-raised TaskFailedError
            # and should use the configured degraded path. Other exceptions
            # (notably timeout/cancellation) retain their existing propagation
            # semantics. A failing fallback never becomes a successful result.
            if breaker:
                await breaker.record_failure(error=e)

            await self.learning_engine.record_metric("task_error", 1)
            if fallback and isinstance(e, QueueFullError):
                logger.info(f"Queue is full, using fallback: {e}")
                try:
                    return await fallback(*args, **kwargs)
                except Exception as fallback_error:
                    logger.error(f"Fallback also failed: {fallback_error}")

            raise

    async def health_check(self) -> dict[str, Any]:
        """
        Comprehensive health check of all components.

        Returns:
            Health status dictionary suitable for monitoring
        """
        uptime = time.monotonic() - (self._start_time or 0)

        return {
            "status": "healthy" if self._initialized else "initializing",
            "uptime_seconds": round(uptime, 2),
            "components": {
                "queue": {
                    "status": "running"
                    if self.queue._worker_task and not self.queue._worker_task.done()
                    else "stopped",
                    "metrics": self.queue.get_metrics(),
                },
                "redis": await self.redis.health_check(),
                "learning_engine": self.learning_engine.get_learning_status(),
                "circuit_breakers": {
                    name: cb.get_status() for name, cb in self._circuit_breakers.items()
                },
            },
            "config_summary": {
                "max_concurrent": self.config.QUEUE_MAX_CONCURRENT_TASKS,
                "self_healing": self.config.SELF_HEALING_ENABLED,
                "learning": self.config.LEARNING_ENABLED,
                "adaptive_cb": self.config.CIRCUIT_BREAKER_ADAPTIVE_ENABLED,
            },
        }

    def get_optimization_recommendations(self) -> list[dict[str, Any]]:
        """
        Get current optimization recommendations from learning engine.
        """
        return self.learning_engine.get_recommendations()


# ============================================================================
# CONTEXT MANAGER & FASTAPI INTEGRATION
# ============================================================================

_global_orchestrator: ZeroCostOrchestrator | None = None


def get_orchestrator() -> ZeroCostOrchestrator:
    """Get global orchestrator instance."""
    global _global_orchestrator
    if _global_orchestrator is None:
        _global_orchestrator = ZeroCostOrchestrator()
    return _global_orchestrator


@asynccontextmanager
async def lifespan_manager(app):
    """
    FastAPI lifespan manager for Zero-Cost Architecture.

    Usage in main.py:
        from core.zero_cost_architecture.zero_cost_patch import lifespan_manager

        app.router.lifespan_context = lifespan_manager
    """
    logger.info("🚀 Zero-Cost Architecture starting up...")

    orchestrator = get_orchestrator()
    await orchestrator.initialize()

    # Store in app state for access in endpoints
    app.state.zero_cost_orchestrator = orchestrator

    yield  # Application running

    # Shutdown
    logger.info("🛑 Zero-Cost Architecture shutting down...")
    await orchestrator.shutdown()


# Decorator for easy resilience wrapping
def resilient_execute(
    circuit_breaker: str | None = None,
    priority: TaskPriority = TaskPriority.NORMAL,
    fallback: Callable | None = None,
):
    """
    Decorator for automatic resilient execution.

    Usage:
        @resilient_execute(circuit_breaker="llm_api", priority=TaskPriority.HIGH)
        async def call_llm(prompt: str) -> str:
            # LLM call here
            ...
    """

    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            orchestrator = get_orchestrator()

            async def invoke():
                return await func(*args, **kwargs)

            async def invoke_fallback():
                return await fallback(*args, **kwargs)

            return await orchestrator.execute_with_resilience(
                invoke,
                circuit_breaker=circuit_breaker,
                priority=priority,
                fallback=invoke_fallback if fallback is not None else None,
            )

        return wrapper

    return decorator


# ============================================================================
# UTILITY FUNCTIONS
# ============================================================================


def generate_correlation_id() -> str:
    """Generate a unique correlation ID for request tracing."""
    return f"{uuid.uuid4().hex[:12]}-{int(time.time() * 1000)}"


def sanitize_for_logging(data: Any, max_length: int = 200) -> str:
    """
    Sanitize data for safe logging.

    Removes sensitive information and truncates long strings.
    """
    text = str(data)
    if len(text) > max_length:
        text = text[:max_length] + "..."

    # Remove common sensitive patterns
    import re

    text = re.sub(
        r"(token|key|secret|password|api[_-]?key)\s*[:=]\s*[^\s,]+",
        "[REDACTED]",
        text,
        flags=re.IGNORECASE,
    )

    return text


async def measure_coroutine_performance(
    coro_func: Callable[..., Awaitable[T]], *args, **kwargs
) -> tuple[T, float]:
    """
    Measure coroutine execution time.

    Returns:
        Tuple of (result, duration_seconds)
    """
    start = time.monotonic()
    result = await coro_func(*args, **kwargs)
    duration = time.monotonic() - start
    return result, duration


# Type variable for generic return type
T = TypeVar("T")


# ============================================================================
# EXPORTS
# ============================================================================

__all__ = [
    # Configuration
    "ZeroCostConfig",
    "get_zero_cost_config",
    # Phase 1: Queue
    "InProcessAsyncQueue",
    "PatchQueuePriority",
    "TaskPriority",
    "TaskStatus",
    "QueuedTask",
    "QueueFullError",
    "TaskTimeoutError",
    "TaskFailedError",
    "TaskCancelledError",
    # Phase 2: Redis
    "UpstashRedisClient",
    # Phase 3: Circuit Breaker
    "AdaptiveCircuitBreaker",
    "AdaptiveCircuitBreakerState",
    "BreakerMetrics",
    # Phase 4: Learning
    "PerformanceLearningEngine",
    "LearnedParameter",
    # Integration
    "ZeroCostOrchestrator",
    "get_orchestrator",
    "lifespan_manager",
    "resilient_execute",
    # Utilities
    "generate_correlation_id",
    "sanitize_for_logging",
    "measure_coroutine_performance",
    "CircuitBreakerOpenError",
]


# ============================================================================
# MODULE INITIALIZATION LOGGING
# ============================================================================

logger.info(
    "✅ Zero-Cost Architecture Module Loaded (Phase 1-4)\n"
    "   Phase 1: In-Process Async Queue\n"
    "   Phase 2: Upstash Redis Integration\n"
    "   Phase 3: Self-Healing Adaptive CB\n"
    "   Phase 4: Performance Learning Engine\n"
    "   Cost: $0/month | Status: Ready"
)
