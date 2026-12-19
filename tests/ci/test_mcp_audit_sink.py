"""mcp_audit → mcp_audit_events sink (issue #928, Batch 3c).

What this file is really guarding:

``MCPAuditChainStore.append()`` used to be called only by its own unit tests —
the model, the migration and the verifier existed, but no production code ever
wrote a row, so the "tamper-evident per-agent audit chain" verified an empty
table perfectly. These tests pin the wiring *and* the concurrency bug the wiring
exposed (two concurrent appends for one tenant both read the same prev_hash and
fork the chain).
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import core.mcp_runtime.mcp_audit as mcp_audit  # noqa: E402
from core.kernel import audit_chain  # noqa: E402
from core.kernel.audit_chain import MCPAuditChainStore  # noqa: E402
from core.models.base import Base  # noqa: E402
from core.models.mcp_audit_event import MCPAuditEvent  # noqa: E402


@pytest_asyncio.fixture
async def store() -> AsyncIterator[MCPAuditChainStore]:
    # StaticPool + in-memory keeps ONE database across sessions. Without it each
    # connection gets its own empty :memory: db and concurrent appends look like
    # they "lost" rows (a harness artefact, not the real bug).
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[MCPAuditEvent.__table__])
    maker = async_sessionmaker(engine, expire_on_commit=False)
    yield MCPAuditChainStore(session_maker=maker)
    await engine.dispose()


@pytest.fixture
def chain_spy(store: MCPAuditChainStore, monkeypatch):
    """Point the sink's lazy import at the test store and record every append."""
    calls: list[dict] = []
    real_append = store.append

    async def recording_append(**kwargs):
        calls.append(kwargs)
        return await real_append(**kwargs)

    monkeypatch.setattr(store, "append", recording_append)
    monkeypatch.setattr(audit_chain, "get_audit_chain_store", lambda: store)
    monkeypatch.setattr(mcp_audit, "_chain_unavailable_logged", False, raising=False)
    return calls


def _rows(store: MCPAuditChainStore) -> list[MCPAuditEvent]:
    async def _read():
        async with store._session() as s:  # noqa: SLF001 — test reads the same db
            return (await s.execute(select(MCPAuditEvent).order_by(MCPAuditEvent.ts, MCPAuditEvent.id))).scalars().all()

    return asyncio.get_event_loop().run_until_complete(_read())


# --------------------------------------------------------------------------- #
# Wiring: the sink actually reaches the chain
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_audit_tool_call_appends_to_the_chain(chain_spy, store):
    mcp_audit.audit_tool_call(
        tool_name="graph_query",
        decision="allow",
        risk_level="low",
        tenant_id="t-wire",
        agent_id="agent-7",
        args_hash="deadbeef",
    )
    await asyncio.sleep(0.05)  # let the tracked background task run
    assert len(chain_spy) == 1, "audit_tool_call never reached the chain store"
    call = chain_spy[0]
    assert call["tenant_id"] == "t-wire"
    assert call["tool"] == "graph_query"
    assert call["agent_id"] == "agent-7"
    assert call["args_hash"] == "deadbeef"


@pytest.mark.asyncio
async def test_every_field_the_chain_cares_about_is_forwarded(chain_spy):
    mcp_audit.audit_tool_call(
        tool_name="deploy",
        decision="needs_approval",
        risk_level="high",
        tenant_id="t-fields",
        agent_id="agent-9",
        client_role="operator",
        provider="openai",
        args_hash="cafe",
        result_status="policy_blocked",
        result_ref="run-42",
        error="blocked by policy",
        hitl_required=True,
        hitl_approver="owner@example.com",
    )
    await asyncio.sleep(0.05)
    call = chain_spy[0]
    assert call["client_role"] == "operator"
    assert call["provider"] == "openai"
    assert call["result_status"] == "policy_blocked"
    assert call["result_ref"] == "run-42"
    assert call["error"] == "blocked by policy"
    assert call["hitl_required"] is True
    assert call["hitl_approver"] == "owner@example.com"


@pytest.mark.asyncio
async def test_rows_actually_land_and_link(chain_spy, store):
    for i in range(3):
        mcp_audit.audit_tool_call(
            tool_name="graph_query",
            decision="allow",
            risk_level="low",
            tenant_id="t-land",
            agent_id=f"agent-{i}",
            args_hash=f"h{i}",
        )
    await asyncio.sleep(0.2)

    async with store._session() as s:  # noqa: SLF001
        rows = (await s.execute(select(MCPAuditEvent).order_by(MCPAuditEvent.ts))).scalars().all()
    assert len(rows) == 3, f"expected 3 chained rows, got {len(rows)}"
    prev = ""
    for row in rows:
        assert row.prev_hash == prev, "chain link broken"
        prev = row.entry_hash


# --------------------------------------------------------------------------- #
# The bug the wiring exposed: concurrent appends must not fork the chain
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_concurrent_appends_do_not_fork_the_chain(store):
    """Before the per-tenant lock: 5 concurrent appends produced 2 rows, both
    with prev_hash=\"\" — a silently forked chain. This is the regression pin."""
    await asyncio.gather(*[store.append(tenant_id="t-race", tool="x", agent_id=f"a{i}") for i in range(5)])

    async with store._session() as s:  # noqa: SLF001
        rows = (
            await s.execute(
                select(MCPAuditEvent).where(MCPAuditEvent.tenant_id == "t-race").order_by(MCPAuditEvent.ts)
            )
        ).scalars().all()
    assert len(rows) == 5, f"concurrent appends lost rows: {len(rows)}"
    assert sum(1 for r in rows if r.prev_hash == "") == 1, "chain forked: more than one genesis event"
    prev = ""
    for row in rows:
        assert row.prev_hash == prev
        prev = row.entry_hash


@pytest.mark.asyncio
async def test_different_tenants_keep_separate_chains(store):
    await asyncio.gather(
        store.append(tenant_id="t-a", tool="x"),
        store.append(tenant_id="t-b", tool="x"),
        store.append(tenant_id="t-a", tool="x"),
    )
    async with store._session() as s:  # noqa: SLF001
        rows = (await s.execute(select(MCPAuditEvent).order_by(MCPAuditEvent.ts))).scalars().all()
    per_tenant: dict[str, list[str]] = {}
    for r in rows:
        per_tenant.setdefault(r.tenant_id, []).append(r.prev_hash)
    assert len(per_tenant["t-a"]) == 2
    assert len(per_tenant["t-b"]) == 1
    assert per_tenant["t-b"] == [""]


# --------------------------------------------------------------------------- #
# The sink must never break a tool call, and must not fail silently either
# --------------------------------------------------------------------------- #
def test_sink_failure_does_not_raise_to_the_caller(monkeypatch):
    """No running loop → asyncio.run path. A broken chain must not break the call."""

    class Boom:
        async def append(self, **kwargs):
            raise RuntimeError("database is on fire")

    monkeypatch.setattr(audit_chain, "get_audit_chain_store", lambda: Boom())
    monkeypatch.setattr(mcp_audit, "_chain_unavailable_logged", False, raising=False)
    # must not raise
    mcp_audit.audit_tool_call(
        tool_name="t", decision="allow", risk_level="low", tenant_id="t-boom", args_hash="x"
    )
    assert mcp_audit._chain_unavailable_logged is True, "a chain failure must be observable"  # noqa: SLF001


def test_chain_failure_is_logged_once_then_quiet(monkeypatch, caplog):
    """An unavailable DB must not spam a warning on every single tool call."""
    import logging

    from core.monitoring import logging_config

    monkeypatch.setattr(mcp_audit, "_chain_unavailable_logged", False, raising=False)
    # mcp_audit logs through core's logger, which is loguru whenever loguru is installed
    # (it is in core/requirements.lock) — caplog only sees stdlib records, so capture
    # loguru via a temporary sink; the stdlib fallback logger still goes through caplog.
    loguru_levels: list[str] = []
    sink_id = None
    if logging_config._HAS_LOGURU:  # noqa: SLF001
        sink_id = logging_config.logger.add(lambda m: loguru_levels.append(m.record["level"].name), level="DEBUG")
    try:
        with caplog.at_level(logging.DEBUG):
            mcp_audit._log_chain_failure(RuntimeError("first"))  # noqa: SLF001
            mcp_audit._log_chain_failure(RuntimeError("second"))  # noqa: SLF001
            mcp_audit._log_chain_failure(RuntimeError("third"))  # noqa: SLF001
    finally:
        if sink_id is not None:
            logging_config.logger.remove(sink_id)
    levels = loguru_levels + [r.levelname for r in caplog.records if r.name.startswith("supremeai") or "mcp_audit" in r.name]
    warnings = [lv for lv in levels if lv == "WARNING"]
    assert len(warnings) == 1, f"expected exactly one loud warning, got {len(warnings)}"
    assert levels.count("DEBUG") == 2, f"the repeats must stay at debug level, got {levels}"
