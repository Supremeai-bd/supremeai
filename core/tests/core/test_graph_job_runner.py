"""Long-task runner tests (issue #1796 ধাপ ২).

Locks: engine crash-resume (durable checkpoint → pending node, restart-proof),
runner lifecycle (start/status/result), resume-after-restart, SSE stream
events, and the HTTP surface (start/status/events/resume with JWT override).
"""

import asyncio
import json
import os
import sys
from contextlib import suppress
from unittest.mock import MagicMock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _bootstrap():
    os.environ.setdefault("OPENROUTER_API_KEY", "")
    os.environ.setdefault("HF_API_KEY", "")
    os.environ.setdefault("OLLAMA_URL", "http://127.0.0.1:11434")  # is_local()


_bootstrap()

import pytest  # noqa: E402

from core.persistence import pooled_pg  # noqa: E402
from core.runs.graph_job_runner import (  # noqa: E402
    GraphJobRunner,
    map_graph_final_state,
)
from core.runs.stategraph import END, StateGraph  # noqa: E402

_OK = {"success": True, "provider": "openrouter", "text": "long task done", "cost": 0.01}
_FAIL = {"success": False, "provider": "openrouter", "error": "provider down", "cost": 0.001}


class _FakePooledPg:
    """পুরোনো fake — সত্যিকারের upsert round-trip: execute লেখে, query পড়ে।"""

    def __init__(self):
        self.executed: list[tuple[str, tuple]] = []
        self.queries: list[tuple[str, tuple]] = []
        self._store: dict[str, str] = {}

    def is_configured(self):
        return True

    def execute(self, sql, params=()):
        self.executed.append((sql, params))
        if params and len(params) >= 3 and "graph_checkpoints" in sql:
            self._store[str(params[0])] = params[2]

    def query_dicts(self, sql, params=()):
        self.queries.append((sql, params))
        state = self._store.get(str(params[0])) if params else None
        return [{"state": state}] if state is not None else []


@pytest.fixture()
def fake_pg(monkeypatch):
    fake = _FakePooledPg()
    monkeypatch.setattr(pooled_pg, "is_configured", lambda: True)
    monkeypatch.setattr(pooled_pg, "execute", fake.execute)
    monkeypatch.setattr(pooled_pg, "query_dicts", fake.query_dicts)
    return fake


class _FakeOrchestrator:
    """Runner-এর জন্য হালকা orchestrator প্রতিরূপ — বাস্তব StateGraph ব্যবহার করে।"""

    def __init__(self, router=None, gate=None):
        from core.runs.graph_checkpointer import (
            InMemoryGraphCheckpointer,
            SupabaseGraphCheckpointer,
        )

        self.router = router or MagicMock()
        self._gate = gate
        self._graph_checkpointer = (
            SupabaseGraphCheckpointer() if pooled_pg.is_configured() and os.environ.get("_FAKE_PG_ON")
            else InMemoryGraphCheckpointer()
        )
        self._graph = None

    def _build_execution_graph(self):
        if self._graph is not None:
            return self._graph
        graph = StateGraph()
        router = self.router

        async def prepare(state):
            return {"prepared": True, "effective_type": state.get("task_type", "general")}

        async def generate(state):
            if self._gate is not None:
                # crash-drill: generate থামিয়ে রাখা যায়, যাতে cancel নির্ভরযোগ্যভাবে
                # prepare-checkpoint-এর পরে নামে (race-free)।
                while self._gate["block"]:
                    await asyncio.sleep(0.01)
            return {"raw": router.route_and_generate(prompt=state.get("task", ""))}

        def validate(state):
            return {"verdict": "finish"}

        graph.add_node("prepare", prepare)
        graph.add_node("generate", generate)
        graph.add_node("validate", validate)
        graph.set_entry_point("prepare")
        graph.add_edge("prepare", "generate")
        graph.add_edge("generate", "validate")
        graph.add_conditional_edges("validate", lambda s: s.get("verdict", "finish"), {"finish": END})
        self._graph = graph.compile(checkpointer=self._graph_checkpointer)
        return self._graph


# ── engine crash-resume (durable) ─────────────────────────────────────────────


async def _crash_and_resume_scenario(fake_pg):
    from core.runs.graph_checkpointer import SupabaseGraphCheckpointer

    calls = {"generate": 0}

    def build():
        graph = StateGraph()

        async def prepare(state):
            return {"prepared": True}

        async def generate(state):
            calls["generate"] += 1
            if calls["generate"] == 1:
                await asyncio.sleep(30)  # long — we crash here
            return {"raw": dict(_OK)}

        def validate(state):
            return {"verdict": "finish"}

        graph.add_node("prepare", prepare)
        graph.add_node("generate", generate)
        graph.add_node("validate", validate)
        graph.set_entry_point("prepare")
        graph.add_edge("prepare", "generate")
        graph.add_edge("generate", "validate")
        graph.add_conditional_edges("validate", lambda s: s.get("verdict", "finish"), {"finish": END})
        return graph.compile(checkpointer=SupabaseGraphCheckpointer())

    compiled1 = build()
    task = asyncio.ensure_future(
        compiled1.invoke({"task": "x"}, config={"run_id": "run-crash", "max_iterations": 8})
    )
    # prepare-এর checkpoint DB-তে না পৌঁছানো পর্যন্ত অপেক্ষা, তারপর crash
    for _ in range(200):
        if fake_pg.executed:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    with suppress(asyncio.CancelledError, Exception):
        await task

    # শেষ snapshot-এ __resume_point__ = pending "generate" থাকতে হবে
    assert fake_pg.executed, "no checkpoint landed"
    _, last_params = fake_pg.executed[-1]
    assert last_params[0] == "run-crash" and last_params[1] == "prepare"
    snapshot = json.loads(last_params[2])
    assert snapshot["__resume_point__"] == "generate"

    # "restart": নতুন compiled instance + তাজা backend — fake DB round-trip এখন
    # store-based, তাই prepare-এর snapshot (resume_point=generate) ই ফিরে আসবে।
    compiled2 = build()
    final = await compiled2.resume("run-crash")
    assert final["raw"]["text"] == "long task done"
    assert calls["generate"] == 2  # generate pending node থেকে পুনঃচালু — prepare পুনরায় নয়


def test_engine_resumes_at_pending_node_after_crash(fake_pg):
    asyncio.run(_crash_and_resume_scenario(fake_pg))


# ── mapping ───────────────────────────────────────────────────────────────────


def test_map_graph_final_state_success_and_failure():
    ok = map_graph_final_state({"raw": dict(_OK), "attempts": 1})
    assert ok["success"] is True and ok["result"] == "long task done" and ok["engine"] == "stategraph"
    bad = map_graph_final_state({"raw": dict(_FAIL), "attempts": 1})
    assert bad["success"] is False and bad["result"] == "provider down" and bad["attempts"] == 2


# ── runner lifecycle ──────────────────────────────────────────────────────────


async def _lifecycle_scenario():
    router = MagicMock()
    router.route_and_generate.return_value = dict(_OK)
    runner = GraphJobRunner(orchestrator_factory=lambda: _FakeOrchestrator(router=router))
    ack = await runner.start("write a long report", "coding")
    assert ack["status"] == "running" and ack["run_id"]

    snap = await runner.wait_for_result(ack["run_id"], timeout=10)
    assert snap["status"] == "completed"
    assert snap["result"]["result"] == "long task done"
    assert snap["result"]["engine"] == "stategraph"

    # completed job আবার status-এ stable
    snap2 = await runner.status(ack["run_id"])
    assert snap2["status"] == "completed"
    return runner, ack["run_id"]


def test_runner_lifecycle_start_status_result():
    asyncio.run(_lifecycle_scenario())


async def _resume_after_restart_scenario(fake_pg):
    os.environ["_FAKE_PG_ON"] = "1"
    try:
        gate = {"block": True}
        router = MagicMock()
        router.route_and_generate.return_value = dict(_OK)
        runner1 = GraphJobRunner(
            orchestrator_factory=lambda: _FakeOrchestrator(router=router, gate=gate)
        )
        ack = await runner1.start("restart-proof task", "coding")
        # prepare-এর durable snapshot অপেক্ষা, তারপর generate-এ blocked অবস্থায় crash
        for _ in range(200):
            if fake_pg.executed:
                break
            await asyncio.sleep(0.01)
        assert fake_pg.executed, "no checkpoint landed before crash"
        job = runner1._jobs[ack["run_id"]]
        job["future"].cancel()  # crash simulation
        with suppress(asyncio.CancelledError):
            await job["future"]
        snap = await runner1.status(ack["run_id"])
        assert snap["status"] == "resumable"
        gate["block"] = False  # resume-এর generate এখন এগোতে পারবে

        # "restart": তাজা runner + তাজা orchestrator (একই durable checkpointer রাস্তা)
        runner2 = GraphJobRunner(orchestrator_factory=lambda: _FakeOrchestrator(router=router))
        ack2 = await runner2.resume(ack["run_id"])
        assert ack2["status"] == "running" and ack2.get("resumed") is True
        snap2 = await runner2.wait_for_result(ack["run_id"], timeout=10)
        assert snap2["status"] == "completed"
        assert snap2["result"]["result"] == "long task done"
    finally:
        os.environ.pop("_FAKE_PG_ON", None)


def test_runner_resume_after_restart(fake_pg):
    asyncio.run(_resume_after_restart_scenario(fake_pg))


async def _resume_without_checkpoint_scenario():
    runner = GraphJobRunner(orchestrator_factory=lambda: _FakeOrchestrator())
    with pytest.raises(LookupError):
        await runner.resume("no-such-run")


def test_runner_resume_without_checkpoint_raises_lookup():
    asyncio.run(_resume_without_checkpoint_scenario())


async def _stream_scenario():
    router = MagicMock()
    router.route_and_generate.return_value = dict(_OK)
    runner = GraphJobRunner(orchestrator_factory=lambda: _FakeOrchestrator(router=router))
    ack = await runner.start("stream me", "general")
    snap = await runner.wait_for_result(ack["run_id"], timeout=10)
    assert snap["status"] == "completed"

    events = []
    async for raw in runner.stream_events(ack["run_id"], poll_seconds=0.01):
        events.append(raw)
    text = "".join(events)
    assert "event: status" in text and "event: result" in text and "event: done" in text
    assert "long task done" in text


def test_runner_stream_events_yields_result_and_done():
    asyncio.run(_stream_scenario())


def test_runner_status_unknown_for_untracked_run():
    async def scenario():
        runner = GraphJobRunner(orchestrator_factory=lambda: _FakeOrchestrator())
        snap = await runner.status("never-seen")
        assert snap == {"run_id": "never-seen", "status": "unknown"}

    asyncio.run(scenario())


# ── HTTP surface ──────────────────────────────────────────────────────────────


def _client_with_fake_orchestrator(monkeypatch):
    from core.api.routes import long_tasks as lt
    from core.runs.graph_job_runner import graph_job_runner as singleton

    router = MagicMock()
    router.route_and_generate.return_value = dict(_OK)
    monkeypatch.setattr(singleton, "_orchestrator_factory", lambda: _FakeOrchestrator(router=router))
    monkeypatch.setattr(singleton, "_orchestrator", None)

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(lt.router)
    from core.api.dependencies import get_current_user_token

    app.dependency_overrides[get_current_user_token] = lambda: {"sub": "tester"}
    return TestClient(app)


def test_routes_start_status_events_resume(monkeypatch, fake_pg):
    os.environ["_FAKE_PG_ON"] = "1"
    try:
        client = _client_with_fake_orchestrator(monkeypatch)
        resp = client.post("/api/v1/long-tasks", json={"task": "long via http", "task_type": "coding"})
        assert resp.status_code == 202
        run_id = resp.json()["run_id"]

        # status eventually completed
        for _ in range(100):
            st = client.get(f"/api/v1/long-tasks/{run_id}")
            if st.json().get("status") == "completed":
                break
            import time

            time.sleep(0.02)
        assert st.status_code == 200 and st.json()["result"]["result"] == "long task done"

        # SSE events carry result + done
        ev = client.get(f"/api/v1/long-tasks/{run_id}/events")
        assert ev.status_code == 200
        assert "text/event-stream" in ev.headers["content-type"]
        assert "event: result" in ev.text and "event: done" in ev.text

        # unknown run → 404
        assert client.get("/api/v1/long-tasks/never-seen").status_code == 404
        assert client.post("/api/v1/long-tasks/never-seen/resume").status_code == 404

        # resume of completed returns the stored result immediately
        rs = client.post(f"/api/v1/long-tasks/{run_id}/resume")
        assert rs.status_code == 202 and rs.json()["status"] == "completed"

        # empty task → 422
        assert client.post("/api/v1/long-tasks", json={"task": "   "}).status_code == 422
    finally:
        os.environ.pop("_FAKE_PG_ON", None)


def test_routes_require_auth(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from core.api.routes import long_tasks as lt
    from core.config import settings

    # conftest ALLOW_TEST_AUTH_BYPASS=true দেয় (explicit test opt-in) — এখানে
    # bypass বন্ধ করে প্রকৃত 401 contract যাচাই করছি।
    monkeypatch.setattr(type(settings), "is_bypass_allowed", property(lambda self: False))

    app = FastAPI()
    app.include_router(lt.router)
    client = TestClient(app)
    resp = client.post("/api/v1/long-tasks", json={"task": "x"})
    assert resp.status_code == 401  # no token → rejected
