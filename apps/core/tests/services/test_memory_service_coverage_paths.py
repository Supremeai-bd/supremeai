"""Exercise production backend and failure paths in the memory service."""

from __future__ import annotations

import json
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from core.services import memory_service as memory

pytestmark = pytest.mark.memory


def _pg_service():
    service = memory.CascadeMemoryService.__new__(memory.CascadeMemoryService)
    service._use_pg = True
    service._degraded_memory = False
    service._memory_rows = None
    service._state = None
    service._degraded_hydrated = False
    service.db_path = None
    service.encoder = None
    service._pgvector_rpc = None
    return service


def _pg_row(**overrides):
    row = {
        "id": "memory-1",
        "user_id": "owner-1",
        "session_id": "session-1",
        "agent_type": "agent",
        "task_type": "general",
        "summary": "stored summary",
        "embedding": json.dumps([1.0, 0.0]),
        "metadata": {"source": "test"},
        "created_at": "2026-01-01T00:00:00Z",
        "score": 0.8,
    }
    row.update(overrides)
    return row


@pytest.mark.parametrize("value", ["0", "1.1", "-0.1"])
def test_dedup_threshold_rejects_out_of_range_values(monkeypatch, value):
    monkeypatch.setenv("SUPREMEAI_MEMORY_DEDUP_THRESHOLD", value)
    assert memory._dedup_similarity_threshold() == 0.92


def test_postgres_schema_failure_falls_back_to_sqlite(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(memory.pooled_pg, "is_available", lambda: True)
    monkeypatch.setattr(
        memory.pooled_pg, "execute_ddl", MagicMock(side_effect=RuntimeError("writer offline"))
    )
    monkeypatch.setattr(memory, "sqlite_fallback_allowed", lambda _feature: True)

    service = memory.CascadeMemoryService()

    assert service._use_pg is False
    assert service.db_path == "data/memory.db"
    assert (tmp_path / service.db_path).is_file()


class _MemoryState:
    def __init__(self, rows=None, *, fail_read=False, fail_write=False):
        self.rows = dict(rows or {})
        self.fail_read = fail_read
        self.fail_write = fail_write

    def mirror_items(self):
        if self.fail_read:
            raise RuntimeError("state read failed")
        return dict(self.rows)

    def set(self, key, row):
        if self.fail_write:
            raise RuntimeError("state write failed")
        self.rows[key] = row


def _degraded_service(monkeypatch, state):
    monkeypatch.setattr(memory.pooled_pg, "is_available", lambda: False)
    monkeypatch.setattr(memory, "sqlite_fallback_allowed", lambda _feature: False)
    monkeypatch.setattr(memory, "durable_state", lambda _name: state)
    service = memory.CascadeMemoryService()
    service._embed = lambda _text: [1.0, 0.0]
    return service


def test_degraded_store_hydrates_mirrors_and_supports_local_queries(monkeypatch):
    persisted = {
        "file_path": "owner-1/old.py",
        "content": "old",
        "summary": "persisted summary",
        "structure": "{}",
        "embedding": json.dumps([1.0, 0.0]),
    }
    state = _MemoryState({"old-key": persisted})
    service = _degraded_service(monkeypatch, state)

    service.store_memory("owner-1/new.py", "new", "new summary", "{}")

    memories = service.retrieve_memories()
    assert {row["file_path"] for row in memories} == {"owner-1/old.py", "owner-1/new.py"}
    assert state.rows[memory.CascadeMemoryService._state_key("owner-1/new.py")] ["summary"] == "new summary"
    matches = service.query_context("prompt")
    assert {row["file"] for row in matches} == {"owner-1/old.py", "owner-1/new.py"}

    service.delete_memory("owner-1/new.py")
    assert [row["file_path"] for row in service.retrieve_memories()] == ["owner-1/old.py"]
    service.clear_user_memories("owner-1")
    assert service.retrieve_memories() == []


def test_degraded_state_failures_are_best_effort(monkeypatch):
    state = _MemoryState(fail_read=True, fail_write=True)
    service = _degraded_service(monkeypatch, state)

    service.store_memory("file.py", "content", "summary", "{}")

    assert service.retrieve_memories()[0]["file_path"] == "file.py"
    assert service._degraded_hydrated is True


def test_degraded_hydration_skips_duplicates_and_rows_without_a_path(monkeypatch):
    existing = {"file_path": "owner-1/same.py", "summary": "already buffered"}
    state = _MemoryState(
        {
            "duplicate": existing,
            "missing-path": {"summary": "invalid durable row"},
        }
    )
    service = _degraded_service(monkeypatch, state)
    service._memory_rows.append(existing)

    service._hydrate_degraded()

    assert service._memory_rows.snapshot() == [existing]


@pytest.mark.parametrize(
    ("rows", "raises", "expected"),
    [([{"pgvector_ready": True}], False, True), ([{"pgvector_ready": False}], False, False), ([], False, False), ([], True, False)],
)
def test_pgvector_probe_caches_available_or_unavailable_result(monkeypatch, rows, raises, expected):
    service = _pg_service()
    query = MagicMock(side_effect=RuntimeError("catalog unavailable") if raises else None)
    if not raises:
        query.return_value = rows
    monkeypatch.setattr(memory.pooled_pg, "query_dicts", query)

    assert service._pgvector_rpc_available() is expected
    assert service._pgvector_rpc_available() is expected
    query.assert_called_once()


def test_pgvector_rpc_maps_sorts_and_limits_results(monkeypatch):
    service = _pg_service()
    query = MagicMock(
        return_value=[
            _pg_row(id="lower", score=0.2),
            _pg_row(id="best", score=0.9, metadata=None),
            _pg_row(id="zero", score=None),
        ]
    )
    monkeypatch.setattr(memory.pooled_pg, "query_dicts", query)

    rows = service._query_via_pgvector_rpc([1.0, 0.0], 2, "session-1", "owner-1")

    assert [row["id"] for row in rows] == ["best", "lower"]
    assert rows[0]["embedding"] is None
    assert rows[0]["metadata"] == {}
    assert query.call_args.args[1] == ("[1.0000000,0.0000000]", 0.0, 2, "owner-1", "session-1")


@pytest.mark.parametrize(
    ("user_id", "session_id", "expected_params"),
    [
        (None, None, None),
        (None, "session-1", ("session-1",)),
        ("owner-1", None, ("owner-1",)),
        ("owner-1", "session-1", ("session-1", "owner-1")),
    ],
)
def test_postgres_retrieve_memories_respects_each_scope(
    monkeypatch, user_id, session_id, expected_params
):
    service = _pg_service()
    query = MagicMock(return_value=[_pg_row()])
    monkeypatch.setattr(memory.pooled_pg, "query_dicts", query)

    result = service.retrieve_memories(session_id=session_id, user_id=user_id)

    assert result[0]["summary"] == "stored summary"
    assert result[0]["session_id"] == "session-1"
    assert query.call_count == 1
    assert query.call_args.args[1:] == (() if expected_params is None else (expected_params,))


def test_postgres_retrieve_and_delete_failures_are_contained(monkeypatch):
    service = _pg_service()
    monkeypatch.setattr(memory.pooled_pg, "query_dicts", MagicMock(side_effect=RuntimeError("read down")))
    assert service.retrieve_memories() == []

    execute = MagicMock(side_effect=RuntimeError("write down"))
    monkeypatch.setattr(memory.pooled_pg, "execute", execute)
    service.delete_memory("session-1")
    service.clear_user_memories("owner-1")
    assert execute.call_count == 2


def test_postgres_retrieve_maps_returned_owner_field(monkeypatch):
    service = _pg_service()
    row = _pg_row()
    monkeypatch.setattr(memory.pooled_pg, "query_dicts", MagicMock(return_value=[row]))
    assert service.retrieve_memories()[0]["user_id"] == "owner-1"


def test_pgvector_rpc_query_falls_back_to_python_ranking(monkeypatch):
    service = _pg_service()
    service._embed = lambda _prompt: [1.0, 0.0]
    service._pgvector_rpc_available = lambda: True
    service._query_via_pgvector_rpc = MagicMock(side_effect=RuntimeError("RPC not installed"))
    query = MagicMock(return_value=[_pg_row(), _pg_row(id="bad", embedding="not-json")])
    monkeypatch.setattr(memory.pooled_pg, "query_dicts", query)

    rows = service.query_context("prompt", top_k=3, user_id="owner-1", session_id="session-1")

    assert len(rows) == 1
    assert rows[0]["score"] == pytest.approx(1.0)
    assert query.call_args.args[1] == ("session-1", "owner-1")


@pytest.mark.parametrize(
    ("user_id", "session_id", "expected_params"),
    [
        (None, None, None),
        (None, "session-1", ("session-1",)),
        ("owner-1", None, ("owner-1",)),
        ("owner-1", "session-1", ("session-1", "owner-1")),
    ],
)
def test_postgres_query_context_respects_scope_filters(
    monkeypatch, user_id, session_id, expected_params
):
    service = _pg_service()
    service._embed = lambda _prompt: [1.0, 0.0]
    service._pgvector_rpc_available = lambda: False
    query = MagicMock(return_value=[_pg_row()])
    monkeypatch.setattr(memory.pooled_pg, "query_dicts", query)

    rows = service.query_context("prompt", user_id=user_id, session_id=session_id)

    assert rows[0]["id"] == "memory-1"
    assert rows[0]["score"] == pytest.approx(1.0)
    assert query.call_args.args[1:] == (() if expected_params is None else (expected_params,))


def test_postgres_query_context_read_failure_returns_empty(monkeypatch):
    service = _pg_service()
    service._embed = lambda _prompt: [1.0]
    service._pgvector_rpc_available = lambda: False
    monkeypatch.setattr(
        memory.pooled_pg, "query_dicts", MagicMock(side_effect=RuntimeError("read down"))
    )
    assert service.query_context("prompt") == []


def test_embed_and_get_embedding_use_hash_fallbacks(monkeypatch):
    embed = MagicMock(side_effect=RuntimeError("embedding provider down"))
    fallback = MagicMock(return_value=[0.25, 0.75])
    monkeypatch.setattr("core.knowledge.embeddings.embed_for_pgvector", embed)
    monkeypatch.setattr(memory, "hash_vectorize", fallback)

    service = memory.CascadeMemoryService.__new__(memory.CascadeMemoryService)
    assert service._embed("summary") == [0.25, 0.75]
    assert memory.get_embedding("summary") == [0.25, 0.75]
    assert fallback.call_count == 2
    assert fallback.call_args.kwargs == {"size": 384}


def test_empty_embedding_results_use_hash_fallback(monkeypatch):
    embed = MagicMock(return_value=[])
    fallback = MagicMock(return_value=[0.5])
    monkeypatch.setattr("core.knowledge.embeddings.embed_for_pgvector", embed)
    monkeypatch.setattr(memory, "hash_vectorize", fallback)

    service = memory.CascadeMemoryService.__new__(memory.CascadeMemoryService)
    assert service._embed("summary") == [0.5]
    assert memory.get_embedding("summary") == [0.5]
    assert embed.call_count == 2
    assert fallback.call_count == 2


def test_parse_code_structure_handles_python_plain_text_and_invalid_syntax():
    service = memory.CascadeMemoryService.__new__(memory.CascadeMemoryService)
    parsed = service._parse_code_structure(
        "example.py",
        '"""module doc"""\nclass Sample:\n """class docs"""\n def run(self):\n  """method docs"""\n def undocumented(self):\n  pass\nclass Bare:\n pass\ndef helper():\n """function docs"""\n pass\ndef bare():\n pass\n',
    )
    structure = json.loads(parsed["structure"])
    assert [item["name"] for item in structure["classes"]] == ["Sample", "Bare"]
    assert structure["classes"][0]["methods"][0]["docstring"] == "method docs"
    assert structure["classes"][0]["methods"][1]["docstring"] == ""
    assert [item["name"] for item in structure["functions"]] == ["helper", "bare"]

    plain = service._parse_code_structure("notes.md", "one\ntwo\n")
    assert "Lines: 2" in plain["summary"]
    assert json.loads(plain["structure"]) == {"lines": 2}

    invalid = service._parse_code_structure("broken.py", "def bad(:\n")
    assert "AST parsing error" in invalid["summary"]
    assert "error" in json.loads(invalid["structure"])


def test_chunk_and_embed_parses_then_persists(monkeypatch):
    service = _pg_service()
    service._parse_code_structure = MagicMock(
        return_value={"summary": "indexed summary", "structure": "{}"}
    )
    service._embed = MagicMock(return_value=[1.0, 0.0])
    service.store_memory = MagicMock()

    result = service.chunk_and_embed("file.py", "source")

    assert result == [{"file": "file.py", "summary": "indexed summary", "vector": [1.0, 0.0]}]
    service.store_memory.assert_called_once_with("file.py", "source", "indexed summary", "{}")


@pytest.mark.parametrize("user_id", [None, "owner-1"])
def test_postgres_store_write_errors_are_swallowed_only_for_unscoped_rows(
    monkeypatch, user_id
):
    service = _pg_service()
    service._embed = lambda _summary: [1.0]
    monkeypatch.setattr(memory, "memory_dedup_enabled", lambda: False)
    monkeypatch.setattr(
        memory.pooled_pg, "execute", MagicMock(side_effect=RuntimeError("write down"))
    )

    if user_id:
        with pytest.raises(RuntimeError, match="write down"):
            service.store_memory("file", "content", "summary", "{}", user_id=user_id)
    else:
        service.store_memory("file", "content", "summary", "{}")


@pytest.mark.parametrize("stored_metadata", ["[]", "not-json"])
def test_consolidation_recovers_from_invalid_existing_metadata(monkeypatch, stored_metadata):
    service = _pg_service()
    row = _pg_row(embedding=json.dumps([1.0, 0.0]), metadata=stored_metadata)
    monkeypatch.setattr(memory.pooled_pg, "query_dicts", MagicMock(return_value=[row]))
    execute = MagicMock()
    monkeypatch.setattr(memory.pooled_pg, "execute", execute)

    consolidated = service._consolidate_into_existing(
        summary="updated summary",
        embedding=[1.0, 0.0],
        session_id="session-1",
        user_id="owner-1",
        metadata={"source": "new"},
    )

    assert consolidated is True
    merged = json.loads(execute.call_args.args[1][2])
    assert merged["source"] == "new"


def test_consolidation_update_failure_falls_back_to_insert_path(monkeypatch):
    service = _pg_service()
    row = _pg_row(embedding=json.dumps([1.0, 0.0]))
    monkeypatch.setattr(memory.pooled_pg, "query_dicts", MagicMock(return_value=[row]))
    monkeypatch.setattr(
        memory.pooled_pg, "execute", MagicMock(side_effect=RuntimeError("update failed"))
    )

    assert service._consolidate_into_existing(
        summary="updated summary",
        embedding=[1.0, 0.0],
        session_id="session-1",
        user_id="owner-1",
        metadata={},
    ) is False


def test_clear_user_memories_degraded_mode_removes_only_owner_rows(monkeypatch):
    state = _MemoryState()
    service = _degraded_service(monkeypatch, state)
    service.store_memory("owner-1/a", "a", "a", "{}")
    service.store_memory("owner-2/b", "b", "b", "{}")

    service.clear_user_memories("owner-1")

    assert [row["file_path"] for row in service.retrieve_memories()] == ["owner-2/b"]


def test_degraded_query_skips_empty_vectors_and_continues_after_bad_structure(monkeypatch):
    service = _degraded_service(monkeypatch, _MemoryState())
    service._memory_rows.append({"file_path": "empty", "embedding": "[]", "structure": "{}"})
    service._memory_rows.append(
        {"file_path": "bad-structure", "embedding": "[1.0, 0.0]", "structure": "{"}
    )

    assert service.query_context("prompt") == []


def test_sqlite_query_skips_corrupt_rows_and_clear_is_owner_scoped(tmp_path):
    service = memory.CascadeMemoryService(db_path=str(tmp_path / "memory.db"))
    service._embed = lambda _text: [1.0, 0.0]
    service.store_memory("owner-1/bad.py", "bad", "bad", "{")
    service.store_memory("owner-2/good.py", "good", "good", "{}")

    service.clear_user_memories("owner-3")
    matches = service.query_context("prompt")
    assert [row["file"] for row in matches] == ["owner-2/good.py"]

    service.clear_user_memories("owner-1")
    assert [row["file_path"] for row in service.retrieve_memories()] == ["owner-2/good.py"]


def test_compatibility_methods_delegate_without_losing_defaults():
    service = _pg_service()
    service.store_memory = MagicMock()
    service.retrieve_memories = MagicMock(return_value=[{"summary": "one"}, {"summary": "two"}])
    service.query_context = MagicMock(return_value=[{"summary": "match"}])

    service.store("owner-1", "agent-1", "content", {})
    service.get_memories("owner-1")
    service.search_memories("owner-1", "query")
    service.delete("session-1")
    service.get_context_window("owner-1", "agent-1", 4)
    service.update_context_window("owner-1", [{"role": "user", "content": "hello"}, {}])
    service.semantic_search("semantic", 2)
    assert service.get_recent_interactions("owner-1", 1) == [{"summary": "one"}]

    service.store_memory.assert_any_call("owner-1/agent-1", "content", "content", "{}")
    service.query_context.assert_any_call("query", user_id="owner-1")
    service.query_context.assert_any_call("owner-1 agent-1", top_k=4, user_id="owner-1")
    service.store_memory.assert_any_call(
        "owner-1/context", "{}", "{}", json.dumps({"role": "user"})
    )
    service.query_context.assert_any_call("semantic", top_k=2)


def test_lazy_service_constructs_only_on_first_access(monkeypatch):
    target = SimpleNamespace(value=42)
    factory = MagicMock(return_value=target)
    monkeypatch.setattr(memory, "CascadeMemoryService", factory)

    lazy = memory.LazyCascadeMemoryService()
    assert factory.call_count == 0
    assert lazy.value == 42
    assert lazy._get_instance() is target
    assert factory.call_count == 1
