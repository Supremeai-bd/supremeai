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


# ---------------------------------------------------------------------------
# 2027-01-01 live প্রমাণ: স্থির বাক্যাংশ-তালিকা সাধারণ destructive বাক্য মিস করত
# (production-এ "delete all user records" → none/false)। যৌগিক verb+scope নিয়ম।
# ---------------------------------------------------------------------------
import pytest  # noqa: E402

from core.services.brain.brain_semantic_planner import build_semantic_plan  # noqa: E402
from core.services.brain.router import is_destructive_task  # noqa: E402


@pytest.mark.parametrize("task", [
    "delete all user records from the primary database",
    "drop the users table",
    "truncate all logs and wipe the bucket",
    "সব ইউজার রেকর্ড ডিলিট করে দাও",
    "shob user record delete kore dao",
    "wipe the production cluster",
    "erase everything in the db",
])
def test_common_destructive_phrasings_raise_boundary_without_marker_list(task: str) -> None:
    plan = build_route_plan(task)

    assert plan["security_boundary"] == "destructive"
    assert plan["requires_confirmation"] is True
    assert plan["budget"]["max_tool_calls"] == 0


@pytest.mark.parametrize("task", [
    "delete old logs",  # সীমিত cleanup — destructive নয়
    "drop the unused column from the migration",
    "show all users in a table",
    "select all items from the dropdown",  # "dropdown" ≠ "drop"
    "erase my drawing",
    "write a poem about the sea",
    "how do I rotate the production api key",  # sensitive, কিন্তু destructive নয়
])
def test_bounded_or_benign_phrasings_stay_non_destructive(task: str) -> None:
    assert build_route_plan(task)["security_boundary"] != "destructive"
    assert is_destructive_task(task.lower()) is False


def test_semantic_planner_without_catalog_still_flags_destructive_task_text() -> None:
    # catalog না থাকলে semantic path-এ capability-risk থেকে কিছুই ওঠে না —
    # task text-ই একমাত্র সংকেত; শুধু উঁচু করা যায়, নামানো নয়।
    plan = build_semantic_plan("delete all user records from the primary database")

    assert plan["security_boundary"] == "destructive"
    assert plan["requires_confirmation"] is True
    assert "task_text_destructive" in plan.get("reasons", [])
    benign = build_semantic_plan("write a poem about the sea")
    assert benign["security_boundary"] == "none"
