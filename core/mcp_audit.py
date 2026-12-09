"""MCP Audit Logger — Structured audit trail for every MCP tool call.

বাংলা মন্তব্য: প্রতিটি MCP tool call এর evaluation result এখানে log হয়।
Triple-target:
  1. file logger (always) — structured JSON, best-effort forensics
  2. Supabase ``mcp_audit_log`` (if available) — buffered, queryable rollup
  3. ``mcp_audit_events`` hash chain (if a DB session is available) — the
     *tamper-evident* trail (issue #928), appended through
     ``core.kernel.audit_chain.MCPAuditChainStore``

Why target 3 exists (Batch 3c):

Before this, ``MCPAuditChainStore.append()`` was called only by its own unit
tests. The model, the alembic migration and the chain verifier all existed, but
no production code ever wrote a row — so the "tamper-evident per-agent audit
chain" was decorative: an empty table that verified perfectly. Target 3 closes
that loop from the one place every MCP tool call already passes through.

Ordering matters: the chain is the *authoritative* record, so it is attempted
first and failures are logged at WARNING (loud), while the file/supabase paths
stay best-effort as before. A chain write must never break a tool call, but it
must never fail silently either.

Constitution Compliance:
  - Law #19 (Observable): every tool call traced with decision + risk + latency
  - Law #12 (Verify Before Trust): audit_verify + anomaly rules over a live chain
  - Law #1 (Centralized): single chain store — core/kernel/audit_chain.py
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime
from typing import Any

from core.monitoring.logging_config import logger

_AUDIT_FLUSH_THRESHOLD = 50


class MCPAuditEntry:
    """Single audit record for one tool call evaluation."""

    def __init__(
        self,
        tool_name: str,
        decision: str,
        risk_level: str,
        latency_ms: float = 0.0,
        error: str | None = None,
        tenant_id: str | None = None,
        agent_id: str = "unknown",
        client_role: str = "agent",
        provider: str = "unknown",
        args_hash: str = "",
        result_status: str = "ok",
        result_ref: str | None = None,
        hitl_required: bool = False,
        hitl_approver: str | None = None,
    ) -> None:
        self.id = str(uuid.uuid4())
        self.timestamp = datetime.now(UTC).isoformat()
        self.tool_name = tool_name
        self.decision = decision
        self.risk_level = risk_level
        self.latency_ms = round(latency_ms, 2)
        self.error = error
        # ── MCP Tower gap-4 (issue #928): per-agent verified-audit fields ──
        self.agent_id = agent_id or "unknown"
        self.client_role = client_role or "agent"
        self.provider = provider or "unknown"
        self.args_hash = args_hash
        self.result_status = result_status or ("error" if error else "ok")
        self.result_ref = result_ref
        self.hitl_required = hitl_required
        self.hitl_approver = hitl_approver
        normalized_tenant_id = str(tenant_id or "").strip()
        if not normalized_tenant_id or normalized_tenant_id == "default":
            raise ValueError("MCP audit requires an explicit tenant_id")
        self.tenant_id = normalized_tenant_id
        self.server = os.getenv("MCP_SERVER_NAME", "supremeai-mcp")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "timestamp": self.timestamp,
            "tool_name": self.tool_name,
            "decision": self.decision,
            "risk_level": self.risk_level,
            "latency_ms": self.latency_ms,
            "error": self.error,
            "tenant_id": self.tenant_id,
            "server": self.server,
            "agent_id": self.agent_id,
            "client_role": self.client_role,
            "provider": self.provider,
            "args_hash": self.args_hash,
            "result_status": self.result_status,
            "result_ref": self.result_ref,
            "hitl": {"required": self.hitl_required, "approver": self.hitl_approver},
        }


class MCPAuditLogger:
    """Buffered audit logger — writes to file + optional Supabase."""

    def __init__(self) -> None:
        self._buffer: list[MCPAuditEntry] = []
        self._supabase_ok = False
        self._check_supabase()

    def _check_supabase(self) -> None:
        try:
            from database.supabase_client import db

            self._supabase_ok = db.is_connected() if hasattr(db, "is_connected") else True
        except Exception:
            self._supabase_ok = False

    def log(self, entry: MCPAuditEntry) -> None:
        # Tamper-evident chain first — it is the authoritative record (issue #928).
        _schedule_chain_append(entry)
        # Always log to file (structured JSON)
        logger.info(
            "mcp_audit",
            extra={"mcp_audit": entry.to_dict()},
        )
        self._buffer.append(entry)
        if len(self._buffer) >= _AUDIT_FLUSH_THRESHOLD:
            self.flush()

    def flush(self) -> None:
        if not self._buffer:
            return
        if self._supabase_ok:
            try:
                from database.supabase_client import db

                rows = [e.to_dict() for e in self._buffer]
                # upsert into mcp_audit_log table (created via migration)
                db.client.table("mcp_audit_log").upsert(rows).execute()
            except Exception as e:
                logger.debug(f"MCP audit flush to Supabase failed: {e}")
        self._buffer.clear()


# ── Tamper-evident chain sink (issue #928 / Batch 3c) ──────────────────

_chain_unavailable_logged = False


async def _append_to_chain(entry: MCPAuditEntry) -> None:
    """Append one audit entry to the ``mcp_audit_events`` hash chain.

    Raises nothing to the caller: ``_schedule_chain_append`` is the boundary that
    decides how a failure surfaces (loud log, never a broken tool call).
    """
    from core.kernel.audit_chain import get_audit_chain_store

    await get_audit_chain_store().append(
        tenant_id=entry.tenant_id,
        tool=entry.tool_name,
        agent_id=entry.agent_id,
        client_role=entry.client_role,
        provider=entry.provider,
        args_hash=entry.args_hash,
        result_status=entry.result_status,
        result_ref=entry.result_ref,
        error=entry.error,
        hitl_required=entry.hitl_required,
        hitl_approver=entry.hitl_approver,
    )


def _log_chain_failure(exc: BaseException) -> None:
    global _chain_unavailable_logged
    first_failure = not _chain_unavailable_logged
    _chain_unavailable_logged = True
    # Loud but rate-limited: an unavailable DB must not spam every tool call, yet
    # the first occurrence has to be visible, because a chain that is never
    # written is exactly the failure mode this sink was added to fix.
    if first_failure:
        logger.warning(f"MCP audit chain append failed (will keep retrying, logging once): {exc}")
    else:
        logger.debug(f"MCP audit chain append failed: {exc}")


def _schedule_chain_append(entry: MCPAuditEntry) -> None:
    """Bridge the synchronous ``log()`` call into the async chain store.

    তিনটা পথ, ক্রম অনুসারে:
      1. চলমান event loop থাকলে — tracked background task (`safe_create_task`),
         কারণ tool-call path কখনো DB write-এর জন্য অপেক্ষা করবে না।
      2. loop না থাকলে কিন্তু চেইন ইতিমধ্যে *অন্য কোথাও* use হয়েছে (loop ছিল) —
         এই call-টা অন্য thread থেকে, তাই task তৈরি করা নিরাপদ নয়; শুধু debug.
      3. একেবারে প্রথম call, কোনো loop ছাড়া (script/CLI/test) — `asyncio.run()`.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is not None:
        from core.utils.background_tasks import safe_create_task

        safe_create_task(_append_to_chain(entry), name="mcp-audit-chain-append")
        return

    try:
        asyncio.run(_append_to_chain(entry))
    except Exception as exc:  # noqa: BLE001 — sink must never break the caller
        _log_chain_failure(exc)


# ── Singleton ──────────────────────────────────────────────────────────

_global_audit_logger: MCPAuditLogger | None = None


def get_audit_logger() -> MCPAuditLogger:
    """Returns the singleton MCPAuditLogger instance."""
    global _global_audit_logger
    if _global_audit_logger is None:
        _global_audit_logger = MCPAuditLogger()
    return _global_audit_logger


def audit_tool_call(
    tool_name: str,
    decision: str,
    risk_level: str,
    latency_ms: float = 0.0,
    error: str | None = None,
    tenant_id: str | None = None,
    agent_id: str = "unknown",
    client_role: str = "agent",
    provider: str = "unknown",
    args_hash: str = "",
    result_status: str = "ok",
    result_ref: str | None = None,
    hitl_required: bool = False,
    hitl_approver: str | None = None,
) -> None:
    """Convenience: create entry + log in one call."""
    logger_instance = get_audit_logger()
    # বাংলা মন্তব্য: tenant_id অবশ্যই entry-তে যাবে — MCPAuditEntry এক্সপ্লিসিট টেন্যান্ট
    # কনটেক্সট ছাড়া ValueError ছুড়ে দেয় (Constitution Law #19: observable audit trail)।
    entry = MCPAuditEntry(
        tool_name=tool_name,
        decision=decision,
        risk_level=risk_level,
        latency_ms=latency_ms,
        error=error,
        tenant_id=tenant_id,
        agent_id=agent_id,
        client_role=client_role,
        provider=provider,
        args_hash=args_hash,
        result_status=result_status,
        result_ref=result_ref,
        hitl_required=hitl_required,
        hitl_approver=hitl_approver,
    )
    logger_instance.log(entry)
