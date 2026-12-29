"""Unit tests for SemanticCache hot-path wiring in LLMGateway.acompletion."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from core.llm.llm_gateway import semantic_cache_hook as hook


@pytest.fixture(autouse=True)
def _reset_hook(monkeypatch):
    hook.reset_semantic_cache_hook_for_tests()
    monkeypatch.setenv("SUPREMEAI_SEMANTIC_CACHE_ENABLED", "1")
    yield
    hook.reset_semantic_cache_hook_for_tests()


@pytest.mark.asyncio
async def test_semantic_cache_lookup_returns_hit_with_zero_cost(monkeypatch):
    fake_cache = SimpleNamespace(
        query_similar=AsyncMock(
            return_value=SimpleNamespace(
                provider="qdrant", model="cached_semantic", response="cached answer"
            )
        )
    )
    monkeypatch.setattr(hook, "_get_cache", lambda: fake_cache)

    res = await hook.maybe_semantic_cache_lookup(
        prompt_text="What is SupremeAI?",
        task_type="general",
        tenant_id="t1",
        stream=False,
    )
    assert res is not None
    assert res["success"] is True
    assert res["cached"] is True
    assert res["cost"] == 0.0
    assert res["text"] == "cached answer"
    assert res["cache_provider"] == "qdrant"


@pytest.mark.asyncio
async def test_semantic_cache_skips_when_streaming_or_disabled(monkeypatch):
    fake_cache = SimpleNamespace(query_similar=AsyncMock(), set=AsyncMock())
    monkeypatch.setattr(hook, "_get_cache", lambda: fake_cache)

    assert (
        await hook.maybe_semantic_cache_lookup(
            prompt_text="hi", task_type="general", tenant_id="t1", stream=True
        )
        is None
    )
    fake_cache.query_similar.assert_not_called()

    monkeypatch.setenv("SUPREMEAI_SEMANTIC_CACHE_ENABLED", "0")
    assert (
        await hook.maybe_semantic_cache_lookup(
            prompt_text="hi", task_type="general", tenant_id="t1", stream=False
        )
        is None
    )
    fake_cache.query_similar.assert_not_called()


@pytest.mark.asyncio
async def test_semantic_cache_store_and_fail_open_on_error(monkeypatch):
    fake_cache = SimpleNamespace(
        query_similar=AsyncMock(side_effect=RuntimeError("vector db down")),
        set=AsyncMock(side_effect=RuntimeError("write failed")),
    )
    monkeypatch.setattr(hook, "_get_cache", lambda: fake_cache)

    # Lookup fails open -> returns None without raising
    res = await hook.maybe_semantic_cache_lookup(
        prompt_text="hello", task_type="general", tenant_id="t1", stream=False
    )
    assert res is None

    # Store fails open -> does not raise
    await hook.maybe_semantic_cache_store(
        prompt_text="hello",
        response_text="world",
        provider="groq",
        model="llama-3",
        task_type="general",
        tenant_id="t1",
        stream=False,
    )
    fake_cache.set.assert_awaited_once()
