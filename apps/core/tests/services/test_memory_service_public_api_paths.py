"""Cover Supabase-backed and async public memory API contracts."""

from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from core.services import memory_service as memory

pytestmark = pytest.mark.memory


def test_supabase_client_creation_uses_service_key_and_caches(monkeypatch):
    monkeypatch.setattr(memory, "_supabase_client", None)
    monkeypatch.setattr(memory, "settings", SimpleNamespace(supabase_url="https://db.example"))
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-key")
    monkeypatch.setenv("SUPABASE_KEY", "fallback-key")
    create_client = MagicMock(return_value=object())
    fake_module = ModuleType("supabase")
    fake_module.create_client = create_client
    monkeypatch.setitem(sys.modules, "supabase", fake_module)

    client = memory._get_supabase()

    assert client is memory._get_supabase()
    create_client.assert_called_once_with("https://db.example", "service-key")


def test_supabase_client_missing_credentials_returns_none(monkeypatch):
    monkeypatch.setattr(memory, "_supabase_client", None)
    monkeypatch.setattr(memory, "settings", SimpleNamespace(supabase_url=""))
    for name in ("SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_KEY", "SUPABASE_ANON_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert memory._get_supabase() is None


def test_supabase_client_initialization_errors_fall_back_cleanly(monkeypatch):
    monkeypatch.setattr(memory, "_supabase_client", None)
    monkeypatch.setattr(memory, "settings", SimpleNamespace(supabase_url="https://db.example"))
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-key")
    fake_module = ModuleType("supabase")
    fake_module.create_client = MagicMock(side_effect=RuntimeError("bad credentials"))
    monkeypatch.setitem(sys.modules, "supabase", fake_module)

    assert memory._get_supabase() is None


@pytest.mark.asyncio
async def test_save_memory_supabase_success_returns_id_and_dual_writes(monkeypatch):
    monkeypatch.setattr(memory, "get_embedding", lambda _summary: [0.1, 0.2])
    client = MagicMock()
    client.table.return_value.insert.return_value.execute.return_value = SimpleNamespace(
        data=[{"id": "supabase-id"}]
    )
    monkeypatch.setattr(memory, "_get_supabase", lambda: client)
    dual_write = MagicMock(side_effect=RuntimeError("ssot unavailable"))
    monkeypatch.setattr("core.memory.ssot_adapter.dual_write_route_memory", dual_write)

    result = await memory.save_memory(session_id="session-1", summary="summary", user_id="owner-1")

    assert result == {"success": True, "id": "supabase-id"}
    assert client.table.call_args.args == ("ai_memory",)
    dual_write.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("insert_error", [False, True])
async def test_save_memory_falls_back_to_cascade_when_supabase_does_not_save(
    monkeypatch, insert_error
):
    monkeypatch.setattr(memory, "get_embedding", lambda _summary: [0.1])
    client = MagicMock()
    if insert_error:
        client.table.return_value.insert.return_value.execute.side_effect = RuntimeError("offline")
    else:
        client.table.return_value.insert.return_value.execute.return_value = SimpleNamespace(data=[])
    monkeypatch.setattr(memory, "_get_supabase", lambda: client)
    store = MagicMock()
    monkeypatch.setattr(memory.memory_service, "store_memory", store)
    monkeypatch.setattr("core.memory.ssot_adapter.dual_write_route_memory", MagicMock())

    result = await memory.save_memory(session_id="session-2", summary="summary")

    assert result == {"success": True, "id": "session-2", "backend": "cascade"}
    store.assert_called_once()


@pytest.mark.asyncio
async def test_save_memory_reports_cascade_failure(monkeypatch):
    monkeypatch.setattr(memory, "get_embedding", lambda _summary: [0.1])
    monkeypatch.setattr(memory, "_get_supabase", lambda: None)
    monkeypatch.setattr(
        memory.memory_service,
        "store_memory",
        MagicMock(side_effect=RuntimeError("cascade unavailable")),
    )

    result = await memory.save_memory(session_id="session-3", summary="summary")

    assert result == {"success": False, "error": "cascade unavailable"}


@pytest.mark.asyncio
async def test_recall_failure_and_semantic_cache_shapes_are_safe(monkeypatch):
    monkeypatch.setattr(memory, "_get_supabase", lambda: None)
    monkeypatch.setattr(memory, "get_embedding", lambda _text: [0.1])
    monkeypatch.setattr(
        memory.memory_service,
        "query_context",
        MagicMock(side_effect=RuntimeError("cascade unavailable")),
    )
    assert await memory.recall_memories(task_description="prompt", user_id="owner-1") == []

    recall = AsyncMock(
        side_effect=[
            [{"task_type": "semantic_cache", "metadata": {"response": "cached"}}],
            [{"task_type": "ordinary", "metadata": {"response": "not cached"}}],
            [{"task_type": "semantic_cache", "metadata": "malformed"}],
            RuntimeError("cache backend failed"),
        ]
    )
    monkeypatch.setattr(memory, "recall_memories", recall)
    assert await memory.get_semantic_cache("prompt", user_id="owner-1") == "cached"
    assert await memory.get_semantic_cache("prompt", user_id="owner-1") is None
    assert await memory.get_semantic_cache("prompt", user_id="owner-1") is None
    assert await memory.get_semantic_cache("prompt", user_id="owner-1") is None


@pytest.mark.asyncio
async def test_semantic_cache_set_and_healing_event_forward_canonical_metadata(monkeypatch):
    save = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(memory, "save_memory", save)

    await memory.set_semantic_cache("prompt", "answer", session_id="session-1", user_id="owner-1")
    assert save.await_args.kwargs == {
        "session_id": "session-1",
        "summary": "prompt",
        "task_type": "semantic_cache",
        "agent_type": "system",
        "metadata": {"response": "answer"},
        "user_id": "owner-1",
    }

    await memory.save_healing_event(
        component="router",
        category="recovery",
        fix_applied="restarted",
        success=False,
        issue_id="INC-7",
        message="retry failed",
    )
    healing = save.await_args.kwargs
    assert healing["session_id"] == "healing:router"
    assert "INC-7" in healing["summary"] and "failed" in healing["summary"]
    assert healing["metadata"]["issue_id"] == "INC-7"

    await memory.save_healing_event(
        component="cache", category="repair", fix_applied="cleared", success=True
    )
    assert " — " not in save.await_args.kwargs["summary"]

    save.side_effect = RuntimeError("primary memory store failed")
    await memory.set_semantic_cache("prompt", "answer")


@pytest.mark.asyncio
async def test_session_summary_gateway_dict_and_object_responses(monkeypatch):
    from core.llm import llm_gateway

    save = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(memory, "save_memory", save)
    gateway = SimpleNamespace(acompletion=AsyncMock(return_value={"text": "concise recap"}))
    monkeypatch.setattr(llm_gateway, "get_llm_gateway", lambda: gateway)

    result = await memory.summarize_and_save_session(
        session_id="session-9", messages=[{"role": "user", "content": "question"}], user_id="owner-9"
    )

    assert result == {"success": True}
    assert save.await_args.kwargs["summary"] == "concise recap"
    assert save.await_args.kwargs["metadata"] == {"message_count": 1}
    assert save.await_args.kwargs["user_id"] == "owner-9"

    choice = SimpleNamespace(message=SimpleNamespace(content="choice recap"))
    response = SimpleNamespace(choices=[choice])
    gateway.acompletion = AsyncMock(return_value=response)
    await memory.summarize_and_save_session(session_id="session-10", messages=[])
    assert save.await_args.kwargs["summary"] == "choice recap"


@pytest.mark.asyncio
async def test_session_summary_uses_raw_text_for_empty_gateway_and_gateway_errors(monkeypatch):
    from core.llm import llm_gateway

    save = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(memory, "save_memory", save)
    messages = [{"content": "fallback text"}]
    monkeypatch.setattr(llm_gateway, "get_llm_gateway", lambda: None)
    await memory.summarize_and_save_session(session_id="session-11", messages=messages)
    assert save.await_args.kwargs["summary"] == "unknown: fallback text"

    empty_choices = SimpleNamespace(acompletion=AsyncMock(return_value=SimpleNamespace(choices=[])))
    monkeypatch.setattr(llm_gateway, "get_llm_gateway", lambda: empty_choices)
    await memory.summarize_and_save_session(session_id="session-12", messages=messages)
    assert save.await_args.kwargs["summary"] == "unknown: fallback text"

    empty_content = SimpleNamespace(
        acompletion=AsyncMock(
            return_value=SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=None))]
            )
        )
    )
    monkeypatch.setattr(llm_gateway, "get_llm_gateway", lambda: empty_content)
    await memory.summarize_and_save_session(session_id="session-13", messages=messages)
    assert save.await_args.kwargs["summary"] == "unknown: fallback text"

    failing = SimpleNamespace(acompletion=AsyncMock(side_effect=RuntimeError("gateway down")))
    monkeypatch.setattr(llm_gateway, "get_llm_gateway", lambda: failing)
    await memory.summarize_and_save_session(session_id="session-14", messages=messages)
    assert save.await_args.kwargs["summary"] == "unknown: fallback text"
