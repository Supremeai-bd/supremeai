"""Durable StateGraph checkpointer tests (issue #1796 ধাপ ১).

Locks: backend factory selection (default memory = zero behavior change),
SupabaseGraphCheckpointer upsert/load semantics against a fake pooled_pg,
fail-open contract (DB failures never break a run), and the full engine +
orchestrator integration on the supabase backend.
"""

import asyncio
import os
import sys
from unittest.mock import MagicMock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _bootstrap():
    os.environ.setdefault("OPENROUTER_API_KEY", "")
    os.environ.setdefault("HF_API_KEY", "")
    os.environ.setdefault("OLLAMA_URL", "http://127.0.0.1:11434")  # is_local()


_bootstrap()

import pytest  # noqa: E402

from core.agents.framework.autonomous_task_orchestrator import (  # noqa: E402
    AutonomousTaskOrchestrator,
)
from core.persistence import pooled_pg  # noqa: E402
from core.runs.graph_checkpointer import (  # noqa: E402
    InMemoryGraphCheckpointer,
    SupabaseGraphCheckpointer,
    build_graph_checkpointer,
)
from core.runs.stategraph import END, StateGraph, StateGraphError  # noqa: E402


class _FakePooledPg:
    """pooled_pg-এর ফেক — প্রতিটি ফাংশন monkeypatch-এ বসানো হয়।"""

    def __init__(self, rows=None, fail_execute=False, configured=True):
        self.executed: list[tuple[str, tuple]] = []
        self.queries: list[tuple[str, tuple]] = []
        self._rows = rows or []
        self._fail_execute = fail_execute
        self.configured = configured

    def is_configured(self):
        return self.configured

    def execute(self, sql, params=()):
        self.executed.append((sql, params))
        if self._fail_execute:
            raise RuntimeError("db down")

    def query_dicts(self, sql, params=()):
        self.queries.append((sql, params))
        return self._rows


@pytest.fixture()
def fake_pg(monkeypatch):
    fake = _FakePooledPg()
    monkeypatch.setattr(pooled_pg, "is_configured", lambda: fake.configured)
    monkeypatch.setattr(pooled_pg, "execute", fake.execute)
    monkeypatch.setattr(pooled_pg, "query_dicts", fake.query_dicts)
    return fake


# ── factory selection ─────────────────────────────────────────────────────────


def test_default_backend_is_memory(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_GRAPH_CHECKPOINT_BACKEND", raising=False)
    cp = build_graph_checkpointer()
    assert isinstance(cp, InMemoryGraphCheckpointer)


def test_supabase_backend_selected_when_postgres_configured(monkeypatch, fake_pg):
    monkeypatch.setenv("SUPREMEAI_GRAPH_CHECKPOINT_BACKEND", "supabase")
    cp = build_graph_checkpointer()
    assert isinstance(cp, SupabaseGraphCheckpointer)


def test_supabase_backend_falls_back_honestly_without_postgres(monkeypatch, fake_pg):
    fake_pg.configured = False
    monkeypatch.setenv("SUPREMEAI_GRAPH_CHECKPOINT_BACKEND", "supabase")
    cp = build_graph_checkpointer()
    assert isinstance(cp, InMemoryGraphCheckpointer)


def test_supabase_backend_falls_back_when_pooled_pg_raises(monkeypatch, fake_pg):
    def boom():
        raise RuntimeError("import-time failure")

    monkeypatch.setattr(pooled_pg, "is_configured", boom)
    monkeypatch.setenv("SUPREMEAI_GRAPH_CHECKPOINT_BACKEND", "supabase")
    assert isinstance(build_graph_checkpointer(), InMemoryGraphCheckpointer)


# ── SupabaseGraphCheckpointer semantics ───────────────────────────────────────


def test_save_upserts_run_snapshot(fake_pg):
    cp = SupabaseGraphCheckpointer()
    cp.save_graph_state("run-1", "validate", {"raw": {"success": True}, "attempts": 0}, 3)

    assert len(fake_pg.executed) == 1
    sql, params = fake_pg.executed[0]
    assert "INSERT INTO public.graph_checkpoints" in sql and "ON CONFLICT (run_id)" in sql
    assert params[0] == "run-1" and params[1] == "validate" and params[3] == 3
    assert '"raw"' in params[2]  # jsonb payload


def test_save_is_fail_open(fake_pg):
    fake_pg._fail_execute = True
    cp = SupabaseGraphCheckpointer()
    # বাংলা: DB নেমে গেলেও save কখনো raise করবে না — রান চলতে থাকবে।
    cp.save_graph_state("run-2", "generate", {"ok": True}, 1)


def test_load_returns_latest_state_dict(fake_pg):
    fake_pg._rows = [{"state": {"attempts": 1, "raw": {"success": False}}}]
    cp = SupabaseGraphCheckpointer()
    state = cp.load_graph_state("run-3")
    assert state == {"attempts": 1, "raw": {"success": False}}
    assert "WHERE run_id = %s" in fake_pg.queries[0][0]
    assert fake_pg.queries[0][1] == ("run-3",)


def test_load_handles_json_string_and_empty(fake_pg):
    cp = SupabaseGraphCheckpointer()
    fake_pg._rows = [{"state": '{"value": 7}'}]
    assert cp.load_graph_state("run-4") == {"value": 7}
    fake_pg._rows = []
    assert cp.load_graph_state("run-5") is None


def test_load_is_fail_open(fake_pg):
    def boom(sql, params=()):
        raise RuntimeError("db down")

    fake_pg.query_dicts = boom
    cp = SupabaseGraphCheckpointer()
    assert cp.load_graph_state("run-6") is None


def test_unconfigured_postgres_drops_checkpoint_honestly(fake_pg):
    fake_pg.configured = False
    cp = SupabaseGraphCheckpointer()
    cp.save_graph_state("run-7", "validate", {}, 0)
    assert fake_pg.executed == []  # no silent fake-write; warning logged instead
    assert cp.load_graph_state("run-7") is None


def test_serialize_state_survives_non_json_values():
    from core.runs.graph_checkpointer import _serialize_state

    payload = _serialize_state({"raw": {"weird": {1, 2}}})
    assert '"weird"' in payload


# ── engine + orchestrator integration ─────────────────────────────────────────


def _graph_with_backend(cp):
    graph = StateGraph()
    graph.add_node("prepare", lambda s: {"prepared": True})
    graph.add_node("generate", lambda s: {"raw": {"success": True, "text": "ok"}})
    graph.add_node("validate", lambda s: {"verdict": "finish"})
    graph.set_entry_point("prepare")
    graph.add_edge("prepare", "generate")
    graph.add_edge("generate", "validate")
    graph.add_conditional_edges("validate", lambda s: s.get("verdict", "finish"), {"finish": END})
    return graph.compile(checkpointer=cp)


def test_engine_checkpoints_land_in_the_supabase_backend(fake_pg):
    compiled = _graph_with_backend(SupabaseGraphCheckpointer())
    final = asyncio.run(compiled.invoke({"task": "x"}, config={"run_id": "run-9"}))
    assert final.get("raw", {}).get("success") is True

    assert len(fake_pg.executed) == 3  # prepare → generate → validate
    last_sql, last_params = fake_pg.executed[-1]
    assert last_params[1] == "validate"
    assert last_params[0] == "run-9"


def test_engine_resume_reads_the_supabase_backend(fake_pg):
    compiled = _graph_with_backend(SupabaseGraphCheckpointer())
    asyncio.run(compiled.invoke({"task": "x"}, config={"run_id": "run-10"}))
    # বাংলা: শেষ upsert-এর jsonb payload-ই DB ফেরত পাঠাবে — round-trip প্রমাণ।
    last_sql, last_params = fake_pg.executed[-1]
    assert last_params[0] == "run-10" and last_params[1] == "validate"
    fake_pg._rows = [{"state": last_params[2]}]
    saved = SupabaseGraphCheckpointer().load_graph_state("run-10")
    assert saved is not None and saved.get("task") == "x"
    assert saved.get("verdict") == "finish"


def test_orchestrator_uses_supabase_backend_when_env_set(monkeypatch, fake_pg):
    monkeypatch.setenv("SUPREMEAI_GRAPH_CHECKPOINT_BACKEND", "supabase")
    router = MagicMock()
    router.route_and_generate.return_value = {
        "success": True, "provider": "openrouter", "text": "hi", "cost": 0.0,
    }
    orchestrator = AutonomousTaskOrchestrator(model_router=router)
    assert isinstance(orchestrator._graph_checkpointer, SupabaseGraphCheckpointer)

    res = orchestrator.execute_task("checkpoint via supabase", "coding")
    assert res["completed"] is True and res["engine"] == "stategraph"
    assert len(fake_pg.executed) == 3  # prepare → generate → validate


def test_orchestrator_default_stays_in_memory(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_GRAPH_CHECKPOINT_BACKEND", raising=False)
    router = MagicMock()
    router.route_and_generate.return_value = {
        "success": True, "provider": "openrouter", "text": "hi", "cost": 0.0,
    }
    orchestrator = AutonomousTaskOrchestrator(model_router=router)
    assert isinstance(orchestrator._graph_checkpointer, InMemoryGraphCheckpointer)
    orchestrator.execute_task("memory path", "coding")
    assert len(orchestrator._graph_checkpointer._store) == 1


def test_engine_error_still_falls_back_with_durable_backend(monkeypatch, fake_pg):
    monkeypatch.setenv("SUPREMEAI_GRAPH_CHECKPOINT_BACKEND", "supabase")
    router = MagicMock()
    router.route_and_generate.return_value = {
        "success": True, "provider": "openrouter", "text": "hi", "cost": 0.0,
    }
    orchestrator = AutonomousTaskOrchestrator(model_router=router)

    class _Broken:
        async def invoke(self, *a, **k):
            raise StateGraphError("boom")

    orchestrator._build_execution_graph = lambda: _Broken()
    res = orchestrator.execute_task("fallback with durable backend")
    assert res["completed"] is True and "engine" not in res
