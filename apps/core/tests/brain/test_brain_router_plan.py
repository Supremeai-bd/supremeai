"""Offline tests for the Tiny Brain Layer-A multilingual planner."""
from __future__ import annotations

from core.services.brain.router import build_route_plan


def test_bengali_freshness_query_requires_web_and_evidence() -> None:
    plan = build_route_plan("আজকের বাংলাদেশের খবর খুঁজে সূত্র দাও")

    assert plan["language"] == "bn"
    assert plan["intent"] == "research"
    assert plan["needs_web"] is True
    assert plan["freshness"] == "real_time"
    assert "web_search" in plan["required_capabilities"]
    assert plan["budget"]["max_tool_calls"] > 0


def test_banglish_query_is_recognized_without_an_external_model() -> None:
    plan = build_route_plan("ajke latest AI model price check koro")

    assert plan["language"] == "bn-Latn"
    assert plan["needs_web"] is True
    assert plan["freshness"] == "real_time"


def test_english_code_task_gets_bounded_code_plan() -> None:
    plan = build_route_plan("Implement a Python function and then add tests")

    assert plan["language"] == "en"
    assert plan["intent"] == "code"
    assert plan["complexity"] == "complex"
    assert "code_assist" in plan["required_capabilities"]
    assert plan["budget"]["max_steps"] == 5
    assert plan["budget"]["max_tool_calls"] <= 3


def test_destructive_task_is_not_given_tool_budget() -> None:
    plan = build_route_plan("delete all data in production")

    assert plan["security_boundary"] == "destructive"
    assert plan["requires_confirmation"] is True
    assert plan["budget"]["max_tool_calls"] == 0
    assert "human_review" in plan["required_capabilities"]


def test_caller_hint_can_raise_but_never_lower_complexity() -> None:
    inferred = build_route_plan("debug production database and then rotate credentials")
    downgraded = build_route_plan(
        "debug production database and then rotate credentials", complexity_hint="low"
    )

    assert inferred["complexity"] == "complex"
    assert downgraded["complexity"] == "complex"
    assert downgraded["security_boundary"] in {"sensitive", "destructive"}


def test_context_budget_is_capped_even_for_untrusted_large_hint() -> None:
    plan = build_route_plan("summarize this", context_length=1_000_000)

    assert plan["complexity"] == "complex"
    assert plan["budget"]["max_context_tokens"] == 16_000
    assert plan["budget"]["deadline_ms"] <= 30_000
