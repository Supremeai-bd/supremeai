"""Regression battery for core/contracts/canonical_status.py (Issues #1096, #1097).

Locks the two defect classes the root audit found:

  HealthStatus — 5 definitions, 4 vocabularies. `system_deep_health` reported
                 supabase `healthy` on an HTTP 404 while `health_dashboard`
                 reported `unknown` on 401, because they read different value
                 sets. (#1032 is the symptom.)

  TaskType     — 6 definitions across 3 domains. `intent.py` emits `"coding"`
                 while `intelligent_cache_bridge` looks up `"CODE"`; they never
                 match, so the semantic cache never hits and the system never
                 learns. (#1037 is the symptom.)

The consolidation policy these tests enforce is the one already documented in
`core/intent_router.py`: "delete না করে merge/facade রাখা" — merge into the best
implementation, keep a facade, never delete functionality. A prior
consolidation deleted a sync algorithm without a facade and broke its tests.
So: every legacy spelling must still resolve, and nothing may be dropped.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.contracts.canonical_status import (  # noqa: E402
    CiTaskType,
    HealthStatus,
    QueuedTaskType,
    TaskType,
    UnknownHealthStatus,
    UnknownTaskType,
    is_healthy,
    normalize_health_status,
    normalize_task_type,
)


# ── HealthStatus: no legacy spelling may become unrepresentable ─────────────

@pytest.mark.tier1
@pytest.mark.parametrize("legacy,expected", [
    # health_routes.py
    ("healthy", HealthStatus.HEALTHY),
    ("degraded", HealthStatus.DEGRADED),
    ("unhealthy", HealthStatus.UNHEALTHY),
    # health_check.py
    ("unknown", HealthStatus.UNKNOWN),
    # adaptive_engine/health_model.py — UPPERCASE
    ("HEALTHY", HealthStatus.HEALTHY),
    ("DEGRADED", HealthStatus.DEGRADED),
    ("WARNING", HealthStatus.DEGRADED),
    ("CRITICAL", HealthStatus.UNHEALTHY),
    ("MAINTENANCE", HealthStatus.MAINTENANCE),
    # worker_service.py — worker-lifecycle words
    ("ready", HealthStatus.HEALTHY),
    ("not_ready", HealthStatus.UNHEALTHY),
])
def test_every_legacy_health_spelling_still_resolves(legacy, expected):
    """The union must cover all five prior definitions — nothing dropped."""
    assert normalize_health_status(legacy) is expected


@pytest.mark.tier1
def test_health_status_is_case_insensitive():
    assert normalize_health_status("Healthy") is HealthStatus.HEALTHY
    assert normalize_health_status("  READY  ") is HealthStatus.HEALTHY


@pytest.mark.tier1
def test_unknown_health_status_raises_instead_of_being_coerced():
    """Coercing an unclassifiable status to `unknown` is how a false-green
    survives. The system must surface it instead."""
    with pytest.raises(UnknownHealthStatus):
        normalize_health_status("definitely-not-a-status")


@pytest.mark.tier1
def test_is_healthy_is_fail_closed():
    assert is_healthy("healthy") is True
    assert is_healthy("HEALTHY") is True
    assert is_healthy("ready") is True
    # Everything else — including garbage — is NOT healthy.
    for v in ("degraded", "unhealthy", "unknown", "maintenance", "garbage", None):
        assert is_healthy(v) is False, v


@pytest.mark.tier1
def test_health_status_enum_is_lowercase_on_the_wire():
    """External consumers (UptimeRobot, Render probes) expect lowercase."""
    for member in HealthStatus:
        assert member.value == member.value.lower(), member


# ── TaskType: the cache loop must be closable ───────────────────────────────

@pytest.mark.tier1
@pytest.mark.parametrize("legacy,expected", [
    # intent.py
    ("general", TaskType.GENERAL),
    ("coding", TaskType.CODING),
    ("translation", TaskType.TRANSLATION),
    ("sentiment", TaskType.SENTIMENT),
    ("vision", TaskType.VISION),
    ("reasoning", TaskType.REASONING),
    ("admin", TaskType.ADMIN),
    # intelligent_cache_bridge.py — the vocabulary that never matched
    ("code", TaskType.CODING),
    ("CODE", TaskType.CODING),
    ("chat", TaskType.GENERAL),
    ("CHAT", TaskType.GENERAL),
    ("bengali", TaskType.TRANSLATION),
    ("summarize", TaskType.SUMMARIZATION),
    ("translate", TaskType.TRANSLATION),
    ("classify", TaskType.CLASSIFICATION),
    ("debug", TaskType.DEBUGGING),
    ("refactor", TaskType.CODING),
    # dynamic_ai/orchestrator.py
    ("code_generation", TaskType.CODING),
    ("code_review", TaskType.REVIEW),
    ("creative_writing", TaskType.CREATIVE),
    ("summarization", TaskType.SUMMARIZATION),
    # multi_account_rotator.py
    ("debugging", TaskType.DEBUGGING),
])
def test_every_legacy_task_type_still_resolves(legacy, expected):
    assert normalize_task_type(legacy) is expected


@pytest.mark.tier1
def test_the_cache_loop_now_closes():
    """THE headline fix for #1037.

    `intent.py` classifies as "coding"; `intelligent_cache_bridge` looked up
    "CODE". Both normalise to the same canonical value, so the cache key
    matches and the semantic cache can finally hit.
    """
    emitted_by_intent = "coding"
    looked_up_by_cache = "CODE"
    assert normalize_task_type(emitted_by_intent) is normalize_task_type(looked_up_by_cache)


@pytest.mark.tier1
def test_every_cache_bridge_vocabulary_word_maps_into_the_canonical_set():
    """No word from the bridge's set may fall outside the union."""
    bridge_words = ["code", "reasoning", "bengali", "chat", "summarize",
                    "translate", "classify", "debug", "refactor", "review"]
    for w in bridge_words:
        assert normalize_task_type(w) in set(TaskType), w


@pytest.mark.tier1
def test_unknown_task_type_raises():
    with pytest.raises(UnknownTaskType):
        normalize_task_type("not-a-real-task-type")


# ── The two genuinely-different domains are honestly renamed, not deleted ───

@pytest.mark.tier1
def test_queued_task_types_are_preserved_verbatim():
    """`CODE_PUSH`/`VPN_SWITCH` are queued worker jobs, not LLM intents. They
    keep every value — the collision was the name, not the data."""
    assert {t.value for t in QueuedTaskType} == {
        "CODE_PUSH", "NEW_SITE_VISIT", "SKILL_GENERATION",
        "VPN_SWITCH", "AUTO_EVOLUTION_PATCH", "HITL_SUSPENSION",
    }


@pytest.mark.tier1
def test_ci_task_types_are_preserved_verbatim():
    assert {t.value for t in CiTaskType} == {
        "audit", "fix", "review", "ci-fix",
        "security", "cleanup", "verification", "merge",
    }


@pytest.mark.tier1
def test_renamed_domains_no_longer_collide_with_task_type():
    """After the rename, `TaskType` no longer shares a name with a queue or CI
    vocabulary — which is what removes them from the duplicate-class count."""
    assert "CODE_PUSH" not in {t.value for t in TaskType}
    assert "ci-fix" not in {t.value for t in TaskType}


# ── Consolidation policy: merge, never regress ──────────────────────────────

@pytest.mark.tier1
def test_no_legacy_value_was_dropped_in_health_status():
    """Union guarantee: every value from all five prior definitions maps in."""
    prior_values = {
        "healthy", "degraded", "unhealthy", "unknown",              # 3 defs
        "HEALTHY", "DEGRADED", "WARNING", "CRITICAL", "MAINTENANCE",  # health_model
        "ready", "not_ready",                                        # worker_service
    }
    for v in prior_values:
        assert normalize_health_status(v) in set(HealthStatus), v


@pytest.mark.tier1
def test_no_legacy_value_was_dropped_in_task_type():
    prior_values = [
        "general", "coding", "translation", "sentiment", "vision", "reasoning", "admin",
        "code", "chat", "bengali", "summarize", "translate", "classify", "debug",
        "refactor", "review",
        "code_generation", "code_review", "creative_writing", "summarization",
        "debugging",
    ]
    for v in prior_values:
        assert normalize_task_type(v) in set(TaskType), v


@pytest.mark.tier1
def test_guard_exempts_a_name_only_while_its_canonical_module_exists():
    """The canonical-home exemption must re-arm if the module is deleted,
    otherwise it becomes a permanent hole in the duplicate check."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "dg", ROOT / "scripts" / "ci" / "duplication_guard.py")
    dg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dg)  # type: ignore[union-attr]

    # present -> exempt
    assert dg._canonical_home_ok("HealthStatus", ["core/contracts/canonical_status.py"], ROOT)
    # absent -> NOT exempt
    assert not dg._canonical_home_ok("NotAVocabulary", ["a.py"], ROOT)
