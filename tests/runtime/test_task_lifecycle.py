"""Roadmap M2/M3 (2026-12-29): agent task lifecycle contract tests.

`apps/core/agents/runtime/task_lifecycle.py` হলো task lifecycle-এর SSOT state
machine — supervisor/tower/worker কেউ নিজের নিয়ম বানাতে পারবে না। এই টেস্টগুলো
চুক্তি লক করে: transitions, lease expiry (stale recovery), idempotency,
retry/backoff, cancellation। সব সময় inject করা — deterministic।

বাংলা (placement note): মডিউলটি file-path দিয়ে লোড করা হয়, কারণ
`apps.core.agents` প্যাকেজ init eager-ভাবে sqlalchemy-চেইন import করে — তার
failure mode এই pure মডিউলের টেস্টে ঢুকতে দেওয়া ঠিক নয় (validate_config_registry
-এর spec_from_file_location প্যাটার্ন)। module নিজে intra-repo import করে না,
তাই path-load হুবহু সেই কোডই চালায়।
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_SPEC_PATH = REPO / "apps" / "core" / "agents" / "runtime" / "task_lifecycle.py"

_spec = importlib.util.spec_from_file_location("audit_task_lifecycle", _SPEC_PATH)
task_lifecycle = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("audit_task_lifecycle", task_lifecycle)
_spec.loader.exec_module(task_lifecycle)

DuplicateTask = task_lifecycle.DuplicateTask
InvalidTransition = task_lifecycle.InvalidTransition
RetryPolicy = task_lifecycle.RetryPolicy
TaskLifecycleMachine = task_lifecycle.TaskLifecycleMachine
LifecycleTaskStatus = task_lifecycle.LifecycleTaskStatus


class FakeClock:
    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_machine(max_attempts: int = 3) -> tuple[TaskLifecycleMachine, FakeClock]:
    clock = FakeClock()
    machine = TaskLifecycleMachine(
        now_fn=clock,
        retry_policy=RetryPolicy(max_attempts=max_attempts, backoff_base_seconds=2.0, backoff_cap_seconds=60.0),
    )
    return machine, clock


def test_happy_path_queued_to_completed():
    machine, _ = make_machine()
    machine.enqueue("t1", idempotency_key="k1")
    assert machine.status_of("t1") is LifecycleTaskStatus.QUEUED
    machine.claim("t1", claimed_by="builder-a")
    machine.start("t1", actor="builder-a")
    machine.complete("t1", actor="builder-a")
    assert machine.status_of("t1") is LifecycleTaskStatus.COMPLETED
    path = [(t.from_status.value, t.to_status.value) for t in machine.audit_trail]
    assert path == [("queued", "claimed"), ("claimed", "running"), ("running", "completed")]


def test_illegal_transition_fails_loud():
    machine, _ = make_machine()
    machine.enqueue("t2")
    with pytest.raises(InvalidTransition):
        machine.start("t2", actor="nobody")  # queued → running অবৈধ


def test_unknown_task_fails_loud():
    machine, _ = make_machine()
    with pytest.raises(InvalidTransition):
        machine.claim("missing", claimed_by="x")


def test_duplicate_idempotency_key_rejected_and_resolvable():
    machine, _ = make_machine()
    machine.enqueue("t3", idempotency_key="dup-key")
    with pytest.raises(DuplicateTask):
        machine.enqueue("t4", idempotency_key="dup-key")
    assert machine.resolve_idempotent("dup-key") == "t3"


def test_lease_required_and_expiry_blocks_start():
    machine, clock = make_machine()
    machine.enqueue("t5")
    machine.claim("t5", claimed_by="builder-b", lease_seconds=10)
    clock.advance(11)
    with pytest.raises(InvalidTransition, match="lease expired"):
        machine.start("t5", actor="builder-b")


def test_expire_stale_claims_reaps_and_audits():
    machine, clock = make_machine()
    machine.enqueue("t6")
    machine.claim("t6", claimed_by="builder-c", lease_seconds=5)
    clock.advance(6)
    expired = machine.expire_stale_claims()
    assert expired == ["t6"]
    assert machine.status_of("t6") is LifecycleTaskStatus.FAILED
    # বাংলা: reap-ও audit trail-এ থাকবে (M7 শর্ত)।
    assert any(t.to_status is LifecycleTaskStatus.FAILED and "lease expired" in t.reason for t in machine.audit_trail)


def test_lease_renewal_extends_window():
    machine, clock = make_machine()
    machine.enqueue("t7")
    machine.claim("t7", claimed_by="builder-d", lease_seconds=10)
    clock.advance(9)
    renewed_at = machine.renew_lease("t7", actor="builder-d", lease_seconds=10)
    assert renewed_at == clock.now + 10
    clock.advance(9)
    machine.start("t7", actor="builder-d")  # renewal-এর জোরে এখনো বৈধ
    assert machine.status_of("t7") is LifecycleTaskStatus.RUNNING


def test_retryable_failure_returns_to_queued_with_backoff():
    machine, _ = make_machine()
    machine.enqueue("t8")
    machine.claim("t8", claimed_by="b", lease_seconds=60)
    machine.start("t8", actor="b")
    decision = machine.fail("t8", actor="b", error="connection reset while streaming")
    assert decision.should_retry is True
    assert decision.next_attempt == 2
    assert machine.status_of("t8") is LifecycleTaskStatus.QUEUED
    # বাংলা: exponential backoff 2^1=2s, 2^2=4s — cap 60 এর মধ্যে।
    assert decision.delay_seconds == 2.0
    machine.claim("t8", claimed_by="b2", lease_seconds=60)
    machine.start("t8", actor="b2")
    decision2 = machine.fail("t8", actor="b2", error="rate limit hit")
    assert decision2.should_retry is True and decision2.delay_seconds == 4.0


def test_non_retryable_failure_is_terminal_immediately():
    machine, _ = make_machine()
    machine.enqueue("t9")
    machine.claim("t9", claimed_by="b", lease_seconds=60)
    machine.start("t9", actor="b")
    decision = machine.fail("t9", actor="b", error="ValueError: malformed payload")
    assert decision.should_retry is False
    assert machine.status_of("t9") is LifecycleTaskStatus.FAILED


def test_retry_budget_exhaustion_is_terminal():
    machine, _ = make_machine(max_attempts=2)
    machine.enqueue("t10")
    for actor in ("b1", "b2"):
        machine.claim("t10", claimed_by=actor, lease_seconds=60)
        machine.start("t10", actor=actor)
        decision = machine.fail("t10", actor=actor, error="timeout waiting for provider")
    assert machine.status_of("t10") is LifecycleTaskStatus.FAILED
    assert machine.snapshot("t10")["attempts"] == 2


def test_cancellation_rules():
    machine, _ = make_machine()
    machine.enqueue("t11")
    machine.cancel("t11", actor="admin", reason="superseded")
    assert machine.status_of("t11") is LifecycleTaskStatus.CANCELLED
    with pytest.raises(InvalidTransition):
        machine.claim("t11", claimed_by="late-worker")  # terminal থেকে বের হওয়া যায় না


def test_terminal_status_clears_lease():
    machine, _ = make_machine()
    machine.enqueue("t12")
    machine.claim("t12", claimed_by="b", lease_seconds=60)
    machine.start("t12", actor="b")
    machine.complete("t12", actor="b")
    assert machine.snapshot("t12")["lease_until"] is None
