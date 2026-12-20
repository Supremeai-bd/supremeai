"""#1796 ধাপ ২ — durable background execution + resumable SSE tests.

Executor unit tests drive the real RunService against in-memory sqlite
with fake graph runners (success / reported-failure / crash / resume).
API tests drive the real app (missions-test pattern from
``test_run_api.py``): ``POST /{id}/execute`` returns 202 immediately and
the run lands ``succeeded`` in the background; ``GET /{id}/stream``
resumes from ``Last-Event-ID`` without replaying old events.
"""

from __future__ import annotations

import re
import uuid

import pytest
import pytest_asyncio
from core.runs.execution import RunExecutor
from core.runs.service import RunService
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


class _SuccessRunner:
    async def invoke(self, run_id: str, initial_state: dict) -> dict:
        assert initial_state["task"]
        return {"success": True, "result": "done"}

    async def resume(self, run_id: str) -> None:
        return None


class _FailingRunner:
    async def invoke(self, run_id: str, initial_state: dict) -> dict:
        return {"success": False, "error": "upstream said no"}

    async def resume(self, run_id: str) -> None:
        return None


class _CrashingRunner:
    async def invoke(self, run_id: str, initial_state: dict) -> dict:
        raise RuntimeError("kaboom")

    async def resume(self, run_id: str) -> None:
        return None


class _ResumeRunner:
    def __init__(self) -> None:
        self.invoked = False

    async def invoke(self, run_id: str, initial_state: dict) -> dict:
        self.invoked = True
        return {"success": True, "result": "fresh"}

    async def resume(self, run_id: str) -> dict:
        return {"success": True, "result": "from-checkpoint"}


@pytest_asyncio.fixture
async def executor_env():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    from core.models.base import Base
    from core.runs.models import Run, RunEvent

    async with engine.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(c, tables=[Run.__table__, RunEvent.__table__])
        )
    maker = async_sessionmaker(engine, expire_on_commit=False)
    service = RunService()
    executor = RunExecutor(session_factory=lambda: maker(), service=service)
    yield executor, service, maker
    await engine.dispose()


async def _new_run(service: RunService, maker) -> uuid.UUID:  # noqa: ANN001
    async with maker() as session:
        run = await service.create_run(session, run_type="agent", user_id="u-exec")
        await session.commit()
        return run.id


class TestRunExecutor:
    @pytest.mark.asyncio
    async def test_success_walks_lifecycle_to_succeeded(self, executor_env):
        executor, service, maker = executor_env
        rid = await _new_run(service, maker)

        result = await executor.execute(rid, _SuccessRunner(), task="do thing")
        assert result["success"] is True

        async with maker() as session:
            run = await service.get_run(session, rid)
            assert run.status == "succeeded"
            assert run.started_at is not None
            assert run.terminal_at is not None

    @pytest.mark.asyncio
    async def test_reported_failure_lands_failed_deterministic(self, executor_env):
        executor, service, maker = executor_env
        rid = await _new_run(service, maker)

        result = await executor.execute(rid, _FailingRunner(), task="doomed")
        assert result["success"] is False

        async with maker() as session:
            run = await service.get_run(session, rid)
            assert run.status == "failed"
            assert run.retry_class == "deterministic"
            assert run.error == "upstream said no"

    @pytest.mark.asyncio
    async def test_crash_lands_failed_transient_never_raises(self, executor_env):
        executor, service, maker = executor_env
        rid = await _new_run(service, maker)

        result = await executor.execute(rid, _CrashingRunner(), task="boom")
        assert result["success"] is False

        async with maker() as session:
            run = await service.get_run(session, rid)
            assert run.status == "failed"
            assert run.retry_class == "transient"
            assert "kaboom" in (run.error or "")

    @pytest.mark.asyncio
    async def test_resume_prefers_checkpoint_over_fresh_invoke(self, executor_env):
        executor, service, maker = executor_env
        rid = await _new_run(service, maker)
        runner = _ResumeRunner()

        result = await executor.execute(rid, runner, task="x", resume=True)
        assert result["result"] == "from-checkpoint"
        assert runner.invoked is False

    @pytest.mark.asyncio
    async def test_terminal_run_is_not_re_executed(self, executor_env):
        executor, service, maker = executor_env
        rid = await _new_run(service, maker)
        await executor.execute(rid, _SuccessRunner(), task="once")

        result = await executor.execute(rid, _CrashingRunner(), task="twice")
        assert result["error"] == "run_terminal"

        async with maker() as session:
            run = await service.get_run(session, rid)
            assert run.status == "succeeded"  # unchanged, honest no-op


# ── API: execute endpoint + resumable SSE (real app, missions pattern) ──────


@pytest_asyncio.fixture
async def runs_exec_tables(client):
    global _tables_ready2
    if not _tables_ready2:
        from core.missions.models import Mission
        from core.models.base import Base
        from core.runs.models import Run, RunEvent

        import database.session as dbs

        dbs.init_engine()
        engine = dbs.engine
        assert engine.url.get_backend_name() == "sqlite"
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: Base.metadata.create_all(
                    sync_conn,
                    tables=[Mission.__table__, Run.__table__, RunEvent.__table__],
                )
            )
        _tables_ready2 = True
    yield


_tables_ready2 = False


@pytest_asyncio.fixture
async def principal2(client):
    from core.api.dependencies import get_current_user_token
    from core.app import app as application

    def install(sub: str, role: str = "user"):
        application.dependency_overrides[get_current_user_token] = lambda: {
            "sub": sub,
            "role": role,
            "tenant_id": "test-tenant",
        }
        return sub

    yield install
    application.dependency_overrides.pop(get_current_user_token, None)


async def _api_create(client, principal) -> str:  # noqa: ANN001
    sub = f"user-{uuid.uuid4().hex[:10]}"
    principal(sub)
    resp = await client.post("/api/v1/runs", json={"run_type": "agent", "title": "exec run"})
    assert resp.status_code == 201, resp.text
    return resp.json()["run_id"]


class TestExecuteEndpointAndStream:
    @pytest.mark.asyncio
    async def test_execute_returns_202_and_run_succeeds_in_background(
        self, client, runs_exec_tables, principal2, monkeypatch
    ):
        import core.runs.api as runs_api

        import database.session as dbs

        rid = await _api_create(client, principal2)
        maker = async_sessionmaker(dbs.engine, expire_on_commit=False)
        executor = RunExecutor(session_factory=lambda: maker(), service=RunService())
        monkeypatch.setattr(runs_api, "run_executor", executor)
        monkeypatch.setattr(runs_api, "_default_runner", lambda: _SuccessRunner())

        resp = await client.post(f"/api/v1/runs/{rid}/execute", json={"task": "do thing"})
        assert resp.status_code == 202, resp.text

        result = await executor.wait(rid)
        assert result is not None and result["success"] is True

        got = await client.get(f"/api/v1/runs/{rid}")
        assert got.status_code == 200
        assert got.json()["status"] == "succeeded"

    @pytest.mark.asyncio
    async def test_execute_on_terminal_run_conflicts(
        self, client, runs_exec_tables, principal2, monkeypatch
    ):
        import core.runs.api as runs_api

        rid = await _api_create(client, principal2)
        for nxt in ("policy_checked", "planned", "running", "succeeded"):
            resp = await client.post(f"/api/v1/runs/{rid}/transition", json={"to": nxt})
            assert resp.status_code == 200, resp.text

        monkeypatch.setattr(runs_api, "_default_runner", lambda: _SuccessRunner())
        resp = await client.post(f"/api/v1/runs/{rid}/execute", json={"task": "again"})
        assert resp.status_code == 409

    @pytest.mark.asyncio
    async def test_sse_stream_resumes_from_last_event_id(
        self, client, runs_exec_tables, principal2
    ):
        rid = await _api_create(client, principal2)
        for nxt in ("policy_checked", "planned", "running", "succeeded"):
            resp = await client.post(f"/api/v1/runs/{rid}/transition", json={"to": nxt})
            assert resp.status_code == 200, resp.text

        # Terminal run: stream drains events with seq > Last-Event-ID then ends.
        resp = await client.get(
            f"/api/v1/runs/{rid}/stream", headers={"Last-Event-ID": "2"}
        )
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/event-stream")
        body = resp.text
        assert "stream-end" in body

        ids = [int(m) for m in re.findall(r"^id: (\d+)$", body, flags=re.MULTILINE)]
        assert ids, body
        assert min(ids) > 2  # no replay of seq 1..2 — resume is exact
        assert ids == sorted(ids)
