"""#1100 ফেজ ২ — UnifiedModelRouter চুক্তি-টেস্ট।

একক API + strategy-delegation + ক্যানোনিক্যাল-সিদ্ধান্ত ফেরত + নির্ধারণযোগ্যতা।
"""
from __future__ import annotations

import pytest

from core.contracts.routing_decision import CanonicalRoutingDecision, ROUTING_STRATEGIES
from core.intelligence.adaptive_model_router import AdaptiveModelRouter, ModelProfile
from core.llm.model_router import (
    EmptyModelRegistry,
    RoutingStrategy,
    RoutingStrategyNotBacked,
    UnifiedModelRouter,
)
from core.optimization.economic_optimizer import ModelConfig

REGISTRY = {
    "cheap_small": ModelConfig(name="cheap_small", provider="gcp", quality_score=60.0, cost_per_1k_input=0.05, cost_per_1k_output=0.1, tier="FREE"),
    "mid_tier": ModelConfig(name="mid_tier", provider="openai", quality_score=78.0, cost_per_1k_input=0.4, cost_per_1k_output=0.8, tier="STANDARD"),
    "flagship": ModelConfig(name="flagship", provider="anthropic", quality_score=95.0, cost_per_1k_input=3.0, cost_per_1k_output=15.0, tier="PREMIUM"),
}


def _router() -> UnifiedModelRouter:
    return UnifiedModelRouter(registry=dict(REGISTRY))


@pytest.mark.asyncio
async def test_strategy_values_align_with_union_vocabulary():
    # বাংলা: ফেজ ১-এর union vocabulary-র সাথে সারিবদ্ধ — normalize_strategy-সামঞ্জস্য।
    for s in RoutingStrategy:
        assert s.value in ROUTING_STRATEGIES, s.value


@pytest.mark.asyncio
async def test_best_quality_picks_highest_quality_meeting_floor():
    c = await _router().route("hello", strategy="best_quality")
    assert isinstance(c, CanonicalRoutingDecision)
    assert c.strategy == "best_quality"
    assert c.model == "flagship"
    assert c.provider == "anthropic"
    assert "flagship" in c.details["candidates"]


@pytest.mark.asyncio
async def test_quality_floor_excludes_below_floor():
    c = await _router().route("hello", strategy="best_quality", quality_floor=90.0)
    assert c.model == "flagship"
    with pytest.raises(EmptyModelRegistry):
        await _router().route("hello", strategy="best_quality", quality_floor=99.0)


@pytest.mark.asyncio
async def test_cheapest_picks_min_cost_and_tracks_cost():
    c = await _router().route("hello world", strategy="cheapest")
    assert c.strategy == "cheapest"
    assert c.model == "cheap_small"
    assert c.estimated_cost_usd is not None and c.estimated_cost_usd > 0.0
    assert c.details["action"] == "optimal"


@pytest.mark.asyncio
async def test_cheapest_budget_exceeded_is_honest_not_silent():
    c = await _router().route("hello world", strategy="cheapest", budget_usd=0.0000001)
    assert c.details["unaffordable"] is True
    assert c.details["action"] == "reject"
    # খরচ যাই হোক, সিদ্ধান্তে সৎ-রিপোর্টেড
    assert c.estimated_cost_usd is not None


@pytest.mark.asyncio
async def test_empty_registry_is_honest_failure():
    with pytest.raises(EmptyModelRegistry):
        await UnifiedModelRouter(registry={}).route("x", strategy="cheapest")


@pytest.mark.asyncio
async def test_fastest_not_backed_is_honest():
    with pytest.raises(RoutingStrategyNotBacked):
        await _router().route("x", strategy="fastest")


@pytest.mark.asyncio
async def test_adaptive_delegation_projects_canonical():
    adaptive = AdaptiveModelRouter()
    adaptive.register_model(ModelProfile(model_id="qwen2.5_coder", model_name="Qwen", category_scores={"codegen": 88.0}))
    router = UnifiedModelRouter(registry=dict(REGISTRY), adaptive=adaptive)
    c = await router.route("x", strategy="adaptive", category="codegen")
    assert c.strategy == "adaptive"
    assert c.model == "qwen2.5_coder"
    assert c.confidence is not None


@pytest.mark.asyncio
async def test_determinism_same_input_same_decision():
    # বাংলা: ইস্যুর যাচাই-মানদণ্ড — একই ইনপুট → একই সিদ্ধান্ত (pure strategies)।
    r1, r2 = _router(), _router()
    a1 = await r1.route("same prompt", strategy="cheapest")
    a2 = await r2.route("same prompt", strategy="cheapest")
    assert a1.comparable_key() == a2.comparable_key() and a1.model == a2.model
    b1 = await r1.route("same prompt", strategy="best_quality")
    b2 = await r2.route("same prompt", strategy="best_quality")
    assert b1.comparable_key() == b2.comparable_key()
