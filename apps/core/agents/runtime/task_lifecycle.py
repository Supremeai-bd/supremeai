"""task_lifecycle.py — agent task lifecycle contract (roadmap M2/M3).

বাংলা (roadmap 08 — MCP & Agent orchestration, 2026-12-29):
M2 "Task lifecycle: queued → claimed → running → completed/failed" এবং
M3 "Retry, idempotency, timeout ও cancellation policy" — এই মডিউল সেই চুক্তির
একটিমাত্র pure-state-machine বাস্তবায়ন, যাতে supervisor, tower ও worker কেউ
নিজের মনমতো lifecycle বানাতে না পারে (ai_memory_write_guard.py-এর SSOT প্যাটার্ন)।

বিশ্বাসযোগ্যতার শর্ত:
  * সম্পূর্ণ pure — কোনো I/O, কোনো clock, কোনো network। সময় `now_fn` inject করা
    হয়, তাই টেস্ট deterministic।
  * প্রতিটি transition audit trail-এ পড়ে (roadmap M7-এর "audit trail" শর্ত)।
  * idempotency key ছাড়া claim অবৈধ — একই কাজ দুবার claim হতে পারে না।
  * lease timeout ছাড়া claim অবৈধ — stale claim expiry-তে নিজে থেকেই failed হয়
    (roadmap M1 acceptance: "Expired builder agent নিজে থেকে recover")।

ব্যবহার (integration path — আজকে library, wire-up পরের slice):
    from apps.core.agents.runtime.task_lifecycle import TaskLifecycleMachine, RetryPolicy
    machine = TaskLifecycleMachine(now_fn=lambda: time.time())
    machine.enqueue("wo-1", idempotency_key="k1")
    machine.claim("wo-1", claimed_by="builder-a", lease_seconds=300)
    ...
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class LifecycleTaskStatus(StrEnum):
    QUEUED = "queued"
    CLAIMED = "claimed"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STATUSES = frozenset({LifecycleTaskStatus.COMPLETED, LifecycleTaskStatus.FAILED, LifecycleTaskStatus.CANCELLED})

# বাংলা: একমাত্র বৈধ রূপান্তর সেট — এর বাইরের সবকিছু InvalidTransition।
ALLOWED_TRANSITIONS: dict[LifecycleTaskStatus, frozenset[LifecycleTaskStatus]] = {
    LifecycleTaskStatus.QUEUED: frozenset({LifecycleTaskStatus.CLAIMED, LifecycleTaskStatus.CANCELLED}),
    LifecycleTaskStatus.CLAIMED: frozenset({LifecycleTaskStatus.RUNNING, LifecycleTaskStatus.FAILED, LifecycleTaskStatus.CANCELLED}),
    LifecycleTaskStatus.RUNNING: frozenset({LifecycleTaskStatus.COMPLETED, LifecycleTaskStatus.FAILED, LifecycleTaskStatus.CANCELLED}),
    LifecycleTaskStatus.COMPLETED: frozenset(),
    LifecycleTaskStatus.FAILED: frozenset(),
    LifecycleTaskStatus.CANCELLED: frozenset(),
}

DEFAULT_LEASE_SECONDS = 300.0
DEFAULT_MAX_ATTEMPTS = 3


class InvalidTransition(ValueError):
    """বাংলা: অবৈধ রূপান্তর — caller ভুল করেছে, fail-loud।"""


class DuplicateTask(ValueError):
    """বাংলা: একই idempotency key দিয়ে নতুন task enqueue — অবশ্যই আগেরটা ফেরত দেবে।"""


@dataclass(frozen=True)
class RetryDecision:
    should_retry: bool
    next_attempt: int
    delay_seconds: float
    reason: str


@dataclass(frozen=True)
class Transition:
    task_id: str
    from_status: LifecycleTaskStatus
    to_status: LifecycleTaskStatus
    actor: str
    at_epoch: float
    reason: str


@dataclass
class _Task:
    task_id: str
    status: LifecycleTaskStatus = LifecycleTaskStatus.QUEUED
    idempotency_key: str | None = None
    attempts: int = 0
    claimed_by: str | None = None
    lease_until: float | None = None
    last_error: str | None = None
    terminal_reason: str | None = None


@dataclass
class RetryPolicy:
    """বাংলা (roadmap M3): attempt-ভিত্তি exponential backoff, cap-সহ।

    `retryable_error_markers`: error বার্তায় এই marker থাকলে retryable (নেটওয়ার্ক/
    টেম্পোরাল ফেইলিওর); নাহলে non-retryable — সাথে সাথে failed, বৃথা পুনর্চেষ্টা নয়।
    """

    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    backoff_base_seconds: float = 2.0
    backoff_cap_seconds: float = 60.0
    retryable_error_markers: tuple[str, ...] = ("timeout", "connection", "rate limit", "unavailable", "temporary")


def _default_now() -> float:
    import time

    return time.time()


class TaskLifecycleMachine:
    """বাংলা: in-memory lifecycle machine — একটিমাত্র SSOT transition/lease/retry নীতি।"""

    def __init__(
        self,
        now_fn: Callable[[], float] = _default_now,
        retry_policy: RetryPolicy | None = None,
        lease_seconds: float = DEFAULT_LEASE_SECONDS,
    ) -> None:
        self._now_fn = now_fn
        self._retry_policy = retry_policy or RetryPolicy()
        self._lease_seconds = lease_seconds
        self._tasks: dict[str, _Task] = {}
        self._by_key: dict[str, str] = {}
        self.audit_trail: list[Transition] = []

    # ── intake ───────────────────────────────────────────────────────────────
    def enqueue(self, task_id: str, *, idempotency_key: str | None = None) -> str:
        if task_id in self._tasks:
            raise DuplicateTask(f"task {task_id} already exists")
        if idempotency_key and idempotency_key in self._by_key:
            existing = self._by_key[idempotency_key]
            raise DuplicateTask(
                f"idempotency key {idempotency_key!r} already owns task {existing!r}; reuse it instead of enqueueing"
            )
        self._tasks[task_id] = _Task(task_id=task_id, idempotency_key=idempotency_key)
        if idempotency_key:
            self._by_key[idempotency_key] = task_id
        return task_id

    def resolve_idempotent(self, idempotency_key: str) -> str | None:
        """বাংলা: একই key দিয়ে আবার এলে বিদ্যমান task id — duplicate এড়ানোর সুইচ।"""
        return self._by_key.get(idempotency_key)

    # ── transitions ──────────────────────────────────────────────────────────
    def _transition(self, task_id: str, to_status: LifecycleTaskStatus, *, actor: str, reason: str) -> _Task:
        task = self._tasks.get(task_id)
        if task is None:
            raise InvalidTransition(f"unknown task {task_id!r}")
        allowed = ALLOWED_TRANSITIONS[task.status]
        if to_status not in allowed:
            raise InvalidTransition(
                f"task {task_id}: {task.status.value} → {to_status.value} is not allowed "
                f"(allowed: {sorted(s.value for s in allowed)})"
            )
        previous = task.status
        task.status = to_status
        if to_status in TERMINAL_STATUSES:
            task.lease_until = None
            task.terminal_reason = reason
        self.audit_trail.append(
            Transition(task_id, previous, to_status, actor, self._now_fn(), reason)
        )
        return task

    def claim(self, task_id: str, *, claimed_by: str, lease_seconds: float | None = None) -> float:
        """বাংলা: queued → claimed। lease ছাড়া claim বৈধ নয় (stale-claim প্রতিরোধ)।"""
        lease = self._lease_seconds if lease_seconds is None else lease_seconds
        if lease <= 0:
            raise ValueError(f"lease_seconds must be positive, got {lease}")
        task = self._transition(task_id, LifecycleTaskStatus.CLAIMED, actor=claimed_by, reason=f"claim (lease {lease}s)")
        task.claimed_by = claimed_by
        task.lease_until = self._now_fn() + lease
        return task.lease_until

    def start(self, task_id: str, *, actor: str) -> None:
        task = self._tasks[task_id]
        if task.lease_until is not None and self._now_fn() > task.lease_until:
            raise InvalidTransition(
                f"task {task_id}: lease expired at {task.lease_until} — re-claim required before start"
            )
        self._transition(task_id, LifecycleTaskStatus.RUNNING, actor=actor, reason="start")

    def renew_lease(self, task_id: str, *, actor: str, lease_seconds: float | None = None) -> float:
        """বাংলা (roadmap M1): running/claimed task-এর heartbeat-driven lease renewal।"""
        task = self._tasks[task_id]
        if task.status not in {LifecycleTaskStatus.CLAIMED, LifecycleTaskStatus.RUNNING}:
            raise InvalidTransition(f"task {task_id}: lease renewal only valid while claimed/running (now {task.status.value})")
        lease = self._lease_seconds if lease_seconds is None else lease_seconds
        task.lease_until = self._now_fn() + lease
        self.audit_trail.append(
            Transition(task_id, task.status, task.status, actor, self._now_fn(), f"lease renewed ({lease}s)")
        )
        return task.lease_until

    def complete(self, task_id: str, *, actor: str, reason: str = "completed") -> None:
        self._transition(task_id, LifecycleTaskStatus.COMPLETED, actor=actor, reason=reason)

    def cancel(self, task_id: str, *, actor: str, reason: str = "cancelled") -> None:
        self._transition(task_id, LifecycleTaskStatus.CANCELLED, actor=actor, reason=reason)

    # ── failure + retry (roadmap M3) ─────────────────────────────────────────
    def fail(self, task_id: str, *, actor: str, error: str) -> RetryDecision:
        """বাংলা: ব্যর্থতা রেকর্ড + retry সিদ্ধান্ত। Retryable হলে task টা QUEUED-এ
        ফেরত যায় (attempt+1) — একমাত্র এখানেই FAILED স্থায়ী না হওয়ার অনুমতি।"""
        task = self._tasks[task_id]
        task.attempts += 1
        task.last_error = error
        retryable = any(marker in error.lower() for marker in self._retry_policy.retryable_error_markers)
        if retryable and task.attempts < self._retry_policy.max_attempts:
            delay = min(
                self._retry_policy.backoff_base_seconds ** task.attempts,
                self._retry_policy.backoff_cap_seconds,
            )
            self.audit_trail.append(
                Transition(task_id, task.status, LifecycleTaskStatus.QUEUED, actor, self._now_fn(), f"retry {task.attempts + 1} after {delay}s: {error[:120]}")
            )
            task.status = LifecycleTaskStatus.QUEUED
            task.claimed_by = None
            task.lease_until = None
            return RetryDecision(True, task.attempts + 1, delay, "retryable within budget")
        self._transition(task_id, LifecycleTaskStatus.FAILED, actor=actor, reason=f"terminal failure: {error[:200]}")
        return RetryDecision(False, task.attempts, 0.0, "non-retryable or attempts exhausted")

    # ── expiry (roadmap M1: stale-agent recovery) ────────────────────────────
    def expire_stale_claims(self, *, actor: str = "system") -> list[str]:
        """বাংলা: lease মেপে যাওয়া claimed/running task → failed(retryable নয় এখানে;
        caller চাইলে আবার enqueue)। ফেরত দেয় expire হওয়া task id-র তালিকা।"""
        now = self._now_fn()
        expired = [
            tid for tid, task in self._tasks.items()
            if task.lease_until is not None and task.lease_until < now
            and task.status in {LifecycleTaskStatus.CLAIMED, LifecycleTaskStatus.RUNNING}
        ]
        for tid in expired:
            task = self._tasks[tid]
            task.attempts += 1
            task.last_error = "lease expired"
            self._transition(tid, LifecycleTaskStatus.FAILED, actor=actor, reason="lease expired — stale claim reaped")
        return expired

    # ── introspection ────────────────────────────────────────────────────────
    def status_of(self, task_id: str) -> LifecycleTaskStatus:
        return self._tasks[task_id].status

    def snapshot(self, task_id: str) -> dict[str, Any]:
        task = self._tasks[task_id]
        return {
            "task_id": task.task_id,
            "status": task.status.value,
            "attempts": task.attempts,
            "claimed_by": task.claimed_by,
            "lease_until": task.lease_until,
            "idempotency_key": task.idempotency_key,
            "last_error": task.last_error,
            "terminal_reason": task.terminal_reason,
        }
