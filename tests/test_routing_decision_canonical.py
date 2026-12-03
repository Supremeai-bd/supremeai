"""#1100 ফেজ ১ — ক্যানোনিক্যাল RoutingDecision চুক্তি-টেস্ট।

পাঁচ রাউটার-ডোমেইনের সিদ্ধান্ত এখন `to_canonical()` দিয়ে এক ভাষায় প্রজেক্ট
হয় — তুলনাযোগ্যতা (ইস্যুর মূল অভিযোগ) এখানেই প্রমাণিত হয়।
"""
from __future__ import annotations

import pytest

from core.contracts.routing_decision import (
    ROUTING_STRATEGIES,
    CanonicalRoutingDecision,
    normalize_strategy,
)


def _economic():
    from core.optimization.economic_optimizer import ModelConfig
    from core.optimization.economic_optimizer import RoutingDecision as D

    return D(
        model_config=ModelConfig(name="qwen2.5_coder", provider="gcp", cost_per_1k_input=0.2),
        estimated_cost_usd=0.0042,
        is_affordable=True,
        action="optimal",
        candidates=[],
        reason="within free-tier budget",
    )


def _tiers():
    from core.governance.routing_tiers import DecisionResult, RoutingDecision as D, RoutingTier

    return D(
        decision_id="RT-1",
        tier=RoutingTier.AUTOMATIC,
        result=DecisionResult.ALLOW,
        provider="gcp",
        task_type="codegen",
        agent_id="agent-1",
        reason="tier-1 automatic",
    )


def _intelligence():
    from core.intelligence.models import (
        ExecutionBudget,
        IntelligenceTier,
        RoutingDecision as D,
        TaskClassification,
    )

    return D(
        tier=IntelligenceTier.VERIFIED,
        classification=TaskClassification.CODING,
        budget=ExecutionBudget(),
        reason="verified lane",
        audit_id="AUD-9",
    )


def _adaptive():
    from core.intelligence.adaptive_model_router import RoutingDecision as D

    return D(
        selected_model="gemini_flash",
        routing_reason="highest bandit score",
        exploration=False,
        confidence_score=0.87,
        fallback_chain=["qwen2.5_coder"],
    )


def _arbiter():
    from gateway.service.route_arbiter import RoutingDecision as D

    return D(route_type="api-pool", provider="gemini", candidate_slots=[])


ALL_FACTORIES = [_economic, _tiers, _intelligence, _adaptive, _arbiter]


@pytest.mark.parametrize("factory", ALL_FACTORIES, ids=[
    "economic", "governance", "intelligence", "adaptive", "arbiter"])
def test_every_domain_projects_to_canonical(factory):
    c = factory().to_canonical()
    assert isinstance(c, CanonicalRoutingDecision)
    assert c.strategy in ROUTING_STRATEGIES, c.strategy
    assert c.comparable_key()["strategy"] == c.strategy


def test_cross_domain_comparability_same_language():
    # বাংলা: ইস্যুর মূল অভিযোগ — "৫ স্কিমা → তুলনা অসম্ভব"; এখন এক comparable_key।
    keys = [f().to_canonical().comparable_key() for f in ALL_FACTORIES]
    assert len(keys) == 5
    for k in keys:
        assert set(k) == set(keys[0]), "comparable keys must share one schema"


def test_domain_specific_fields_surface():
    assert _economic().to_canonical().model == "qwen2.5_coder"
    assert _economic().to_canonical().estimated_cost_usd == pytest.approx(0.0042)
    assert _tiers().to_canonical().decision_id == "RT-1"
    assert _tiers().to_canonical().tier == "automatic"
    assert _intelligence().to_canonical().decision_id == "AUD-9"
    assert _intelligence().to_canonical().details["classification"] == "coding"
    assert _adaptive().to_canonical().model == "gemini_flash"
    assert _adaptive().to_canonical().confidence == pytest.approx(0.87)
    assert _arbiter().to_canonical().provider == "gemini"
    assert _arbiter().to_canonical().details["candidate_slot_count"] == 0


def test_normalize_strategy_union_vocabulary():
    assert normalize_strategy("cheapest") == "cheapest"
    assert normalize_strategy("Economic") == "cheapest"
    assert normalize_strategy("epsilon_greedy") == "adaptive"
    assert normalize_strategy("stealth-webhook") == "stealth-webhook"
    assert normalize_strategy("Stealth Webhook") == "stealth-webhook"
    assert normalize_strategy("") == "unknown"
    assert normalize_strategy("brand_new_kind") == "brand_new_kind"  # সৎ passthrough


def test_original_domain_classes_unchanged_shape():
    # বাংলা: ফেজ ১ = যোগ, বদল নয় — মূল ফিল্ড-সেট অক্ষত থাকাও চুক্তি।
    from dataclasses import fields as dfields

    from core.intelligence.adaptive_model_router import RoutingDecision as A

    assert [f.name for f in dfields(A)] == [
        "selected_model", "routing_reason", "exploration", "confidence_score", "fallback_chain"]
