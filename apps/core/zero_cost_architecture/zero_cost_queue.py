"""Zero-cost architecture: Phase 1 — in-process async queue.

বাংলা: Phase 1 — Celery/RQ-এর বদলে in-process async queue।
Split out of ``zero_cost_patch_phase1_4`` (P2 large-file split); that module
re-exports every public name, so existing imports keep working.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import (
    Any,
)

from core.monitoring.logging_config import logger
from core.zero_cost_architecture.zero_cost_config import ZeroCostConfig, get_zero_cost_config

# ============================================================================
# PHASE 1: IN-PROCESS ASYNC QUEUE SYSTEM
# ============================================================================


class PatchQueuePriority(Enum):
# Renamed from `TaskPriority` (Issue #1102): a 0-4 numeric scale.
    """Task priority levels for queue ordering."""

    CRITICAL = 0  # System-critical tasks (health checks, recovery)
    HIGH = 1  # User-facing urgent tasks
    NORMAL = 2  # Standard user tasks
    LOW = 3  # Background/batch processing
    DEFERRED = 4  # Can be delayed indefinitely


# বাংলা মন্তব্য: বিদ্যমান caller-এর compatibility; নতুন class-এর একই identity, আলাদা logic নয়।
TaskPriority = PatchQueuePriority


# All members are canonical.
from core.contracts.canonical import TaskStatus  # noqa: F401


@dataclass(order=True)
class QueuedTask:
    """A task in the in-process async queue."""

    priority: TaskPriority
    created_at: float = field(compare=False)
    task_id: str = field(compare=False)
    coro_func: Callable[..., Awaitable[Any]] = field(compare=False)
    args: tuple = field(default=(), compare=False)
    kwargs: dict = field(default_factory=dict, compare=False)
    status: TaskStatus = field(default=TaskStatus.PENDING, compare=False)
    result: Any = field(default=None, compare=False)
    error: Exception | None = field(default=None, compare=False)
    started_at: float | None = field(default=None, compare=False)
    completed_at: float | None = field(default=None, compare=False)
    retries: int = field(default=0, compare=False)
    max_retries: int = field(default=2, compare=False)
    metadata: dict = field(default_factory=dict, compare=False)
    timeout_seconds: float | None = field(default=None, compare=False)
    callback: Callable | None = field(default=None, compare=False)


class InProcessAsyncQueue:
    """
    High-performance In-Process Async Task Queue.

    বাংলা: এটি Celery/RQ-এর বিকল্প। কোনো separate worker process লাগবে না।
    Same process-এ background task execute হবে asyncio দিয়ে।

    ADVANTAGES OVER CELERY/RQ:
    ✅ Zero additional processes (memory efficient)
    ✅ No broker required (Redis only for coordination)
    ✅ Instant task scheduling (no network latency)
    ✅ Shared memory access (no serialization overhead)
    ✅ Perfect for free-tier single-instance deployments

    FEATURES:
    - Priority-based execution
    - Backpressure management
    - Graceful shutdown support
    - Timeout handling
    - Retry with exponential backoff
    - Task cancellation
    - Real-time metrics
    """

    def __init__(self, config: ZeroCostConfig | None = None):
        self.config = config or get_zero_cost_config()

        # Priority queues (one per priority level)
        self._queues: dict[TaskPriority, asyncio.PriorityQueue] = {
            priority: asyncio.PriorityQueue(
                maxsize=self.config.QUEUE_MAX_QUEUE_SIZE // self.config.QUEUE_PRIORITY_LEVELS
            )
            for priority in TaskPriority
        }

        # Active task tracking
        self._active_tasks: dict[str, asyncio.Task[Any]] = {}
        self._task_registry: dict[str, QueuedTask] = {}
        self._running_count: int = 0

        # Synchronization primitives
        self._shutdown_event: asyncio.Event = asyncio.Event()
        self._worker_task: asyncio.Task[None] | None = None
        self._lock: asyncio.Lock = asyncio.Lock()
        self._semaphore: asyncio.Semaphore = asyncio.Semaphore(
            self.config.QUEUE_MAX_CONCURRENT_TASKS
        )

        # Metrics tracking
        self._metrics = QueueMetrics()

        # Callback registry
        self._completion_callbacks: dict[str, list[Callable]] = defaultdict(list)

        logger.info(
            f"InProcessAsyncQueue initialized: max_concurrent={self.config.QUEUE_MAX_CONCURRENT_TASKS}, "
            f"max_queue_size={self.config.QUEUE_MAX_QUEUE_SIZE}"
        )

    async def start(self) -> None:
        """Start the queue worker loop."""
        if self._worker_task and not self._worker_task.done():
            logger.warning("Queue worker already running")
            return

        self._shutdown_event.clear()
        self._worker_task = asyncio.create_task(self._worker_loop(), name="queue_worker")
        logger.info("InProcessAsyncQueue worker started")

    async def stop(self, timeout: float | None = None) -> None:
        """
        Graceful shutdown of the queue.

        বাংলা: Running task গুলো complete হতে দেবে, কিন্তু নতুন task accept করবে না।
        """
        timeout = timeout or self.config.GRACEFUL_SHUTDOWN_TIMEOUT
        logger.info(f"Initiating graceful shutdown (timeout={timeout}s)")

        self._shutdown_event.set()

        if self._worker_task:
            try:
                await asyncio.wait_for(asyncio.shield(self._worker_task), timeout=timeout)
            except (TimeoutError, asyncio.CancelledError):
                logger.warning("Queue shutdown timed out, force cancelling remaining tasks")
                self._worker_task.cancel()
                try:
                    await self._worker_task
                except asyncio.CancelledError:
                    import logging

                    logging.getLogger(__name__).warning("Silenced error in except-pass block")

        # Cancel all active tasks
        async with self._lock:
            for task_id, async_task in list(self._active_tasks.items()):
                if not async_task.done():
                    async_task.cancel()
                    queued_task = self._task_registry.get(task_id)
                    if queued_task:
                        queued_task.status = TaskStatus.CANCELLED

            self._active_tasks.clear()

        logger.info("InProcessAsyncQueue stopped gracefully")

    async def enqueue(
        self,
        coro_func: Callable[..., Awaitable[Any]],
        *args,
        priority: TaskPriority = TaskPriority.NORMAL,
        task_id: str | None = None,
        timeout: float | None = None,
        max_retries: int = 2,
        metadata: dict | None = None,
        callback: Callable | None = None,
        **kwargs,
    ) -> str:
        """
        Enqueue a new task for async execution.

        Args:
            coro_func: Async function to execute
            *args: Positional arguments for the function
            priority: Task priority level
            task_id: Optional custom task ID
            timeout: Per-task timeout override
            max_retries: Maximum retry attempts on failure
            metadata: Arbitrary metadata attached to task
            callback: Function called on completion
            **kwargs: Keyword arguments for the function

        Returns:
            Task ID for tracking

        Raises:
            QueueFullError: If queue is at capacity
        """
        tid = task_id or str(uuid.uuid4())

        # Check backpressure
        await self._check_backpressure()

        # Create task object
        task = QueuedTask(
            priority=priority,
            created_at=time.monotonic(),
            task_id=tid,
            coro_func=coro_func,
            args=args,
            kwargs=kwargs,
            timeout_seconds=timeout or self.config.QUEUE_TASK_TIMEOUT_SECONDS,
            max_retries=max_retries,
            metadata=metadata or {},
            callback=callback,
        )

        # Register task
        self._task_registry[tid] = task

        # Add to appropriate priority queue
        target_queue = self._queues[priority]

        try:
            target_queue.put_nowait((priority.value, task.created_at, task))
            task.status = TaskStatus.QUEUED
            self._metrics.tasks_enqueued += 1
            logger.debug(f"Task {tid} enqueued with priority {priority.name}")
        except asyncio.QueueFull:
            self._metrics.tasks_rejected += 1
            raise QueueFullError(f"Queue at capacity ({self.config.QUEUE_MAX_QUEUE_SIZE})")

        # Register callback if provided
        if callback:
            self._completion_callbacks[tid].append(callback)

        return tid

    async def get_result(self, task_id: str, timeout: float | None = None) -> Any:
        """
        Wait for and retrieve task result.

        Args:
            task_id: Task to wait for
            timeout: Maximum wait time (None = indefinite)

        Returns:
            Task result value

        Raises:
            TaskTimeoutError: If timeout exceeded
            TaskFailedError: If task failed after all retries
        """
        task = self._task_registry.get(task_id)
        if not task:
            raise KeyError(f"Task {task_id} not found")

        # Poll for completion
        start_time = time.monotonic()
        poll_interval = 0.05  # 50ms polling

        while True:
            if task.status in (
                TaskStatus.COMPLETED,
                TaskStatus.FAILED,
                TaskStatus.CANCELLED,
                TaskStatus.TIMEOUT,
            ):
                break

            if timeout and (time.monotonic() - start_time) >= timeout:
                raise TaskTimeoutError(f"Task {task_id} did not complete within {timeout}s")

            await asyncio.sleep(poll_interval)

        if task.status == TaskStatus.COMPLETED:
            return task.result
        elif task.error:
            raise TaskFailedError(f"Task {task_id} failed: {task.error}") from task.error
        elif task.status == TaskStatus.CANCELLED:
            raise TaskCancelledError(f"Task {task_id} was cancelled")
        else:
            raise TaskTimeoutError(f"Task {task_id} timed out")

    async def cancel(self, task_id: str) -> bool:
        """
        Cancel a pending or running task.

        Returns:
            True if cancellation was successful
        """
        task = self._task_registry.get(task_id)
        if not task:
            return False

        if task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED):
            return False

        # Cancel if running
        if task.status == TaskStatus.RUNNING:
            async_task = self._active_tasks.get(task_id)
            if async_task and not async_task.done():
                async_task.cancel()
                try:
                    await async_task
                except asyncio.CancelledError:
                    import logging

                    logging.getLogger(__name__).warning("Silenced error in except-pass block")

        task.status = TaskStatus.CANCELLED
        self._metrics.tasks_cancelled += 1
        logger.info(f"Task {task_id} cancelled")
        return True

    async def _check_backpressure(self) -> None:
        """
        Apply backpressure when queue is getting full.

        বাংলা: Queue ফুল হওয়ার আগেই caller-কে wait করতে বাধ্য করা হয়।
        """
        total_queued = sum(q.qsize() for q in self._queues.values())
        total_capacity = self.config.QUEUE_MAX_QUEUE_SIZE
        usage_ratio = total_queued / total_capacity

        if usage_ratio >= self.config.QUEUE_BACKPRESSURE_THRESHOLD:
            # Calculate wait time based on how full the queue is
            wait_time = min(usage_ratio * 0.5, 2.0)  # Max 2 second delay
            logger.debug(f"Backpressure active: {usage_ratio:.1%} full, waiting {wait_time:.2f}s")
            await asyncio.sleep(wait_time)

    async def _worker_loop(self) -> None:
        """
        Main worker loop that processes tasks from priority queues.

        বাংলা: Priority অনুযায়ী task execute করে। Critical task আগে পাবে।
        """
        logger.info("Queue worker loop started")

        while not self._shutdown_event.is_set():
            try:
                # Try to get next task from highest priority first
                task = await self._get_next_task()

                if task is None:
                    await asyncio.sleep(0.01)  # Small sleep to prevent busy-waiting
                    continue

                # Execute task with semaphore limiting
                await self._execute_task(task)

            except asyncio.CancelledError:
                logger.info("Worker loop cancelled")
                break
            except Exception as e:
                logger.error(f"Worker loop error: {e}")
                await asyncio.sleep(0.1)  # Prevent tight error loop

        logger.info("Worker loop exited")

    async def _get_next_task(self) -> QueuedTask | None:
        """
        Get next task from highest priority non-empty queue.
        """
        for priority in sorted(TaskPriority, key=lambda p: p.value):
            queue = self._queues[priority]
            if not queue.empty():
                try:
                    _, _, task = queue.get_nowait()
                    return task
                except asyncio.QueueEmpty:
                    continue
        return None

    async def _execute_task(self, task: QueuedTask) -> None:
        """
        Execute a single task with timeout and retry logic.
        """
        async with self._semaphore:
            task.status = TaskStatus.RUNNING
            task.started_at = time.monotonic()
            self._running_count += 1
            self._metrics.tasks_started += 1

            async with self._lock:
                self._active_tasks[task.task_id] = asyncio.current_task()

            try:
                # Execute with timeout
                result = await asyncio.wait_for(
                    task.coro_func(*task.args, **task.kwargs), timeout=task.timeout_seconds
                )

                task.result = result
                task.status = TaskStatus.COMPLETED
                task.completed_at = time.monotonic()
                self._metrics.tasks_completed += 1

                duration = task.completed_at - (task.started_at or 0)
                self._metrics.record_execution_duration(duration)

                logger.debug(f"Task {task.task_id} completed in {duration:.2f}s")

                # Invoke callbacks
                await self._invoke_callbacks(task)

            except TimeoutError:
                task.status = TaskStatus.TIMEOUT
                task.error = TaskTimeoutError(f"Task timed out after {task.timeout_seconds}s")
                self._metrics.tasks_timed_out += 1
                logger.warning(f"Task {task.task_id} timed out")

                await self._handle_retry_or_fail(task)

            except asyncio.CancelledError:
                task.status = TaskStatus.CANCELLED
                self._metrics.tasks_cancelled += 1
                logger.info(f"Task {task.task_id} cancelled during execution")
                raise

            except Exception as e:
                task.error = e
                self._metrics.tasks_failed += 1
                logger.warning(f"Task {task.task_id} failed: {e}")

                await self._handle_retry_or_fail(task)

            finally:
                self._running_count -= 1
                async with self._lock:
                    self._active_tasks.pop(task.task_id, None)

    async def _handle_retry_or_fail(self, task: QueuedTask) -> None:
        """
        Handle task failure with retry logic.
        """
        if task.retries < task.max_retries:
            task.retries += 1
            task.status = TaskStatus.PENDING

            # Exponential backoff: 1s, 2s, 4s...
            backoff = min(2**task.retries, 10.0)
            logger.info(
                f"Retrying task {task.task_id} (attempt {task.retries + 1}/{task.max_retries + 1}) in {backoff}s"
            )

            await asyncio.sleep(backoff)

            # Re-enqueue with same priority
            try:
                self._queues[task.priority].put_nowait((task.priority.value, task.created_at, task))
                task.status = TaskStatus.QUEUED
                self._metrics.tasks_retried += 1
            except asyncio.QueueFull:
                task.status = TaskStatus.FAILED
                logger.error(f"Cannot retry task {task.task_id}: queue full")
        else:
            task.status = TaskStatus.FAILED
            task.completed_at = time.monotonic()
            logger.error(
                f"Task {task.task_id} failed permanently after {task.max_retries + 1} attempts"
            )

            await self._invoke_callbacks(task)

    async def _invoke_callbacks(self, task: QueuedTask) -> None:
        """Invoke registered completion callbacks."""
        callbacks = self._completion_callbacks.pop(task.task_id, [])
        for cb in callbacks:
            try:
                if asyncio.iscoroutinefunction(cb):
                    await cb(task)
                else:
                    cb(task)
            except Exception as e:
                logger.error(f"Callback error for task {task.task_id}: {e}")

    def get_metrics(self) -> dict[str, Any]:
        """Get current queue metrics."""
        return {
            **self._metrics.to_dict(),
            "queues": {
                p.name: {"size": q.qsize(), "maxsize": q.maxsize} for p, q in self._queues.items()
            },
            "active_tasks": len(self._active_tasks),
            "running_count": self._running_count,
            "registered_tasks": len(self._task_registry),
            "is_shutdown_requested": self._shutdown_event.is_set(),
        }

    def get_status(self, task_id: str) -> dict[str, Any] | None:
        """Get detailed status of a specific task."""
        task = self._task_registry.get(task_id)
        if not task:
            return None

        return {
            "task_id": task.task_id,
            "status": task.status.value,
            "priority": task.priority.name,
            "created_at": task.created_at,
            "started_at": task.started_at,
            "completed_at": task.completed_at,
            "retries": task.retries,
            "max_retries": task.max_retries,
            "has_error": task.error is not None,
            "error_type": type(task.error).__name__ if task.error else None,
            "metadata": task.metadata,
        }


class QueueMetrics:
    """Thread-safe metrics collection for the queue."""

    def __init__(self):
        self.tasks_enqueued: int = 0
        self.tasks_started: int = 0
        self.tasks_completed: int = 0
        self.tasks_failed: int = 0
        self.tasks_cancelled: int = 0
        self.tasks_timed_out: int = 0
        self.tasks_retried: int = 0
        self.tasks_rejected: int = 0

        # Execution duration tracking for learning
        self._durations: list[float] = []
        self._max_durations: int = 1000

    def record_execution_duration(self, duration: float) -> None:
        """Record task execution duration for learning."""
        self._durations.append(duration)
        if len(self._durations) > self._max_durations:
            self._durations = self._durations[-self._max_durations // 2 :]

    @property
    def avg_duration(self) -> float:
        if not self._durations:
            return 0.0
        return sum(self._durations) / len(self._durations)

    @property
    def p95_duration(self) -> float:
        if not self._durations:
            return 0.0
        sorted_durations = sorted(self._durations)
        idx = int(len(sorted_durations) * 0.95)
        return sorted_durations[min(idx, len(sorted_durations) - 1)]

    @property
    def success_rate(self) -> float:
        total = self.tasks_completed + self.tasks_failed
        if total == 0:
            return 1.0
        return self.tasks_completed / total

    def to_dict(self) -> dict[str, Any]:
        return {
            "tasks_enqueued": self.tasks_enqueued,
            "tasks_started": self.tasks_started,
            "tasks_completed": self.tasks_completed,
            "tasks_failed": self.tasks_failed,
            "tasks_cancelled": self.tasks_cancelled,
            "tasks_timed_out": self.tasks_timed_out,
            "tasks_retried": self.tasks_retried,
            "tasks_rejected": self.tasks_rejected,
            "success_rate": round(self.success_rate, 4),
            "avg_duration_s": round(self.avg_duration, 3),
            "p95_duration_s": round(self.p95_duration, 3),
        }


# Custom Exceptions
class QueueFullError(Exception):
    """Raised when queue is at capacity."""

    pass


class TaskTimeoutError(Exception):
    """Raised when task exceeds its timeout."""

    pass


class TaskFailedError(Exception):
    """Raised when task fails after all retries."""

    pass


class TaskCancelledError(Exception):
    """Raised when task is cancelled."""

    pass
