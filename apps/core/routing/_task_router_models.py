"""Constants and Pydantic models for :mod:`core.routing.task_router`."""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel, Field

# ── Constants ────────────────────────────────────────────────────────────────
# ডিফল্ট lease window — ১০ মিনিট (master plan §৪.3 অনুযায়ী)।
DEFAULT_LEASE_SECONDS: int = 600
# একটি node সর্বোচ্চ কতগুলো concurrent leased task রাখতে পারে।
DEFAULT_MAX_ACTIVE_PER_NODE: int = 2
# একটি task সর্বোচ্চ কতবার lease হয়ে ব্যর্থ/মেয়াদোত্তীর্ণ হতে পারে।
DEFAULT_MAX_ATTEMPTS: int = 3

REDIS_HASH_KEY: str = "supremeai:mesh:tasks"

VALID_TASK_TYPES: frozenset[str] = frozenset(
    {"bash", "pytest", "ollama", "git_push", "file_edit", "custom"}
)
VALID_TASK_STATUSES: frozenset[str] = frozenset(
    {"pending", "leased", "done", "failed", "cancelled"}
)


# ── Pydantic Models ──────────────────────────────────────────────────────────
class TaskRecord(BaseModel):
    """Queue-তে থাকা একটি task-এর পূর্ণ state। In-memory ও Redis উভয়তে এই model।"""

    task_id: str
    task_type: str = Field(..., description=f"One of {sorted(VALID_TASK_TYPES)}")
    title: str = Field(..., min_length=1, max_length=200)
    payload: dict[str, Any] = Field(default_factory=dict)
    required_capabilities: list[str] = Field(default_factory=list)
    target_role: str | None = Field(
        default=None,
        description="নির্দিষ্ট role (planner/coder/tester/gate) হলে শুধু সেই role claim করতে পারবে",
    )
    priority: int = Field(
        default=5, ge=0, le=9, description="বেশি priority = আগে claim হবে (0=সর্বোচ্চ)"
    )
    status: str = Field(default="pending", description=f"One of {sorted(VALID_TASK_STATUSES)}")
    created_at: str  # ISO 8601 UTC
    created_at_epoch: float
    updated_at: str  # ISO 8601 UTC
    lease_node_id: str | None = None
    lease_expires_at: str | None = None
    lease_expires_epoch: float | None = None
    attempts: int = Field(default=0, ge=0)
    max_attempts: int = Field(default=DEFAULT_MAX_ATTEMPTS, ge=1)
    result: dict[str, Any] | None = None
    error: str | None = None


class ClaimedTask(BaseModel):
    """claim_task সফল হলে node যা পায়।"""

    task_id: str
    task_type: str
    title: str
    payload: dict[str, Any]
    lease_expires_at: str
    timeout_hint_seconds: float | None = None


class TaskRouterQueryMixin:
    """Read-only queue queries and expired-lease reaper shared with :class:`TaskRouter`."""

    def __init__(self, redis_client: Any | None = None) -> None:
        self._tasks: dict[str, TaskRecord] = {}
        self._lock = asyncio.Lock()
        self._redis = redis_client

    async def get_task(self, task_id: str) -> TaskRecord | None:
        """একটি task-এর বর্তমান state (lock ছাড়া read — pydantic immutable-ish snapshot)।"""
        async with self._lock:
            return self._tasks.get(task_id)

    async def list_tasks(self, *, status: str | None = None) -> list[TaskRecord]:
        """Queue snapshot — status filter সহ (created_at ascending)।"""
        if status is not None and status not in VALID_TASK_STATUSES:
            raise ValueError(
                f"invalid status {status!r}; expected one of {sorted(VALID_TASK_STATUSES)}"
            )
        async with self._lock:
            await self._reap_expired_leases_locked()
            tasks = [t for t in self._tasks.values() if status is None or t.status == status]
            return sorted(tasks, key=lambda t: (t.priority, t.created_at_epoch))

    async def queue_stats(self) -> dict[str, int]:
        """Queue visibility — dashboard/monitoring-এর জন্য per-status count।"""
        async with self._lock:
            await self._reap_expired_leases_locked()
            stats = {s: 0 for s in VALID_TASK_STATUSES}
            for t in self._tasks.values():
                stats[t.status] = stats.get(t.status, 0) + 1
            return stats

    async def active_task_count(self, node_id: str) -> int:
        """নির্দিষ্ট node-এর এখন কতগুলো leased task আছে।"""
        async with self._lock:
            return sum(
                1
                for t in self._tasks.values()
                if t.status == "leased" and t.lease_node_id == node_id
            )

    async def reap_expired_leases(self) -> list[str]:
        """মেয়াদোত্তীর্ণ lease-এর সব task আবার pending/failed করো — Zero Zombie Tasks।

        Returns: reaped task_id list (monitoring/log-এর জন্য)।
        """
        async with self._lock:
            return await self._reap_expired_leases_locked()

    async def _reap_expired_leases_locked(self) -> list[str]:
        """Caller অবশ্যই self._lock ধরে রাখবে (internal helper)।"""
        from core.monitoring.logging_config import logger

        reaped: list[str] = []
        for record in self._tasks.values():
            if not self._is_expired(record):
                continue
            record.lease_node_id = None
            record.lease_expires_at = None
            record.lease_expires_epoch = None
            record.updated_at = self._now_iso()
            if record.attempts >= record.max_attempts:
                record.status = "failed"
                logger.warning(
                    "task_router: %s lease expired after max attempts — failed",
                    record.task_id,
                )
            else:
                record.status = "pending"
                logger.info(
                    "task_router: %s lease expired — requeued for failover (attempt %d/%d)",
                    record.task_id,
                    record.attempts,
                    record.max_attempts,
                )
            reaped.append(record.task_id)
            await self._redis_persist(record)
        return reaped
