# backend/tools/mcp_server.py
import asyncio
import json
import time
from typing import Any

from core.kernel.audit_chain import args_fingerprint, get_audit_chain_store
from core.mcp_runtime.mcp_audit import audit_tool_call
from core.mcp_runtime.mcp_policy import evaluate_tool_with_dynamic_policy
from core.monitoring.logging_config import logger
from mcp import types
from mcp.server import Server

from tools.graph_service import GraphService

# বাংলা মন্তব্য: নলেজ গ্রাফের জন্য একটি অফিসিয়াল MCP সার্ভার ইনিশিয়ালাইজ করা হচ্ছে
app = Server("supremeai-knowledge-graph")

# বাংলা মন্তব্য (prod-audit P1-9): আগের no-op decorator shim সরানো হলো — নতুন SDK-তে
# (mcp>=1.30) Server-এ list_tools/call_tool নেই, shim handler-কে registered না করেই
# ছেড়ে দিত (client list_tools পেত না)। এখন handler গুলো plain function থাকে, আর
# main()-এর আগে SDK অনুযায়ী আসল registration হয় (নিচে দেখুন)।

graph_service = GraphService()


def _default_policy_role() -> str:
    """Dynamic-policy role যখন caller না দেয়: env override, নইলে internal agent সারফেসের "agent"।"""
    import os

    return os.getenv("MCP_SERVER_POLICY_ROLE", "").strip() or "agent"


def _check_policy(name: str, role: str = "") -> dict[str, Any] | None:
    """Evaluate policy for a tool call. Returns None if allowed, or a dict with denial info.

    বাংলা (২০২৬-১২-৩০, plan P1-7): static evaluate_tool নয় — DB-backed dynamic
    overlay (evaluate_tool_with_dynamic_policy, TS Tower-এর সাথে একই
    tool_access_policy DB): admin role→tool grant বদলালে এই server-এর সিদ্ধান্তও
    ~15s cache TTL-এ বদলায়, deploy ছাড়া। DB অনুপস্থিত হলে evaluator static-এ
    fail-open থাকে (canonical policy অক্ষত)।
    """
    decision, risk_level = evaluate_tool_with_dynamic_policy(
        name, role=role or _default_policy_role()
    )
    if decision == "ALLOW":
        return None
    if decision == "REQUIRE_APPROVAL":
        return {
            "approval_required": True,
            "risk_level": risk_level,
            "tool": name,
            "reason": f"Tool '{name}' is classified as {risk_level}. Requires explicit human approval.",
        }
    return {
        "approval_required": True,
        "risk_level": risk_level,
        "tool": name,
        "reason": f"Tool '{name}' blocked by policy (decision={decision}).",
    }


def _skill_path_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="get_skill_dependencies",
            description="Exposes the entire dependency and connection graph of SupremeAI skills.",
            inputSchema={
                "type": "object",
                "properties": {},
            },
        ),
        types.Tool(
            name="find_optimal_learning_path",
            description="Finds the shortest, optimized chain between two complex skills.",
            inputSchema={
                "type": "object",
                "properties": {
                    "start_skill": {
                        "type": "string",
                        "description": "The starting skill name",
                    },
                    "end_skill": {
                        "type": "string",
                        "description": "The target skill name",
                    },
                },
                "required": ["start_skill", "end_skill"],
            },
        ),
    ]


def _render_deploy_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="get_render_deploy_preflight",
            description="Returns capability-aware preflight overview, limits, and deployment authorization across Render roles.",
            inputSchema={
                "type": "object",
                "properties": {},
            },
        ),
        types.Tool(
            name="get_render_account_status",
            description="Fetch the latest known state, plan, usage, and cooldown for a Render account role.",
            inputSchema={
                "type": "object",
                "properties": {
                    "account_role": {
                        "type": "string",
                        "description": "Render account role, e.g. 'core', 'worker', 'scraper', 'mcp'",
                    },
                },
            },
        ),
        types.Tool(
            name="refresh_render_account_status",
            description="Live query of Render deployment history and quota usage, updating database state and audit log.",
            inputSchema={
                "type": "object",
                "properties": {
                    "account_role": {
                        "type": "string",
                        "description": "Render account role to refresh",
                    },
                    "force": {
                        "type": "boolean",
                        "description": "Force audit even if currently in cooldown (admin only)",
                    },
                },
                "required": ["account_role"],
            },
        ),
    ]


def _mesh_tools() -> list[types.Tool]:
    return [
        # ── MESH-6 (#926): Tower task-queue tools (platform-level) ──
        types.Tool(
            name="mesh_dispatch_task",
            description="MESH-6: Submit a new task to the Tower-native mesh task queue (CAS claim/lease/failover handled by Tower).",
            inputSchema={
                "type": "object",
                "properties": {
                    "task_type": {
                        "type": "string",
                        "description": "One of: bash, pytest, ollama, git_push, file_edit, custom",
                    },
                    "title": {"type": "string", "description": "Short human-readable task title"},
                    "payload": {"type": "object", "description": "Task-type specific payload"},
                    "required_capabilities": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Node capabilities required to claim this task",
                    },
                    "target_role": {
                        "type": "string",
                        "description": "Optional role restriction: planner|coder|tester|gate|observer",
                    },
                    "priority": {
                        "type": "integer",
                        "description": "0 (highest) to 9 (lowest), default 5",
                    },
                },
                "required": ["task_type", "title"],
            },
        ),
        types.Tool(
            name="mesh_task_status",
            description="MESH-6: Get a mesh task's state by task_id, or the whole queue snapshot (stats + tasks) when task_id is omitted.",
            inputSchema={
                "type": "object",
                "properties": {
                    "task_id": {
                        "type": "string",
                        "description": "Task id, or omit for full queue snapshot",
                    },
                },
            },
        ),
        types.Tool(
            name="mesh_release_task",
            description="MESH-6: Cancel/release a pending or leased mesh task (operator action).",
            inputSchema={
                "type": "object",
                "properties": {
                    "task_id": {"type": "string", "description": "Task id to cancel"},
                },
                "required": ["task_id"],
            },
        ),
    ]


def _agent_messaging_tools() -> list[types.Tool]:
    return [
        # ── MCP Tower gap-3 (#927): Agent mailbox tools (platform-level) ──
        types.Tool(
            name="agent_send",
            description="MCP gap-3: Send an agent-to-agent mailbox message (direct to_agent, role broadcast, or topic publish) with reply_to threading and TTL.",
            inputSchema={
                "type": "object",
                "properties": {
                    "from_agent": {"type": "string", "description": "Sender agent id"},
                    "to_agent": {
                        "type": "string",
                        "description": "Recipient agent id, or '*' to broadcast",
                    },
                    "to_role": {
                        "type": "string",
                        "description": "Optional role broadcast gate: planner|coder|tester|gate|observer",
                    },
                    "topic": {
                        "type": "string",
                        "description": "Optional pub/sub topic (recipients must topic_subscribe)",
                    },
                    "body": {"type": "object", "description": "Message payload (max 256KB)"},
                    "reply_to": {
                        "type": "string",
                        "description": "Parent message id for delegation-thread replies",
                    },
                    "ttl_seconds": {
                        "type": "integer",
                        "description": "Time-to-live (default 86400, max 604800)",
                    },
                    "tenant_id": {
                        "type": "string",
                        "description": "Tenant scope — explicit non-default tenant id (required at call time)",
                    },
                },
                "required": ["from_agent", "to_agent"],
            },
        ),
        types.Tool(
            name="agent_inbox",
            description="MCP gap-3: Poll an agent mailbox — visible direct + subscribed/role/topic broadcasts (pull-based pub/sub).",
            inputSchema={
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string", "description": "Mailbox owner agent id"},
                    "role": {
                        "type": "string",
                        "description": "Role gate for broadcast visibility",
                    },
                    "unread_only": {
                        "type": "boolean",
                        "description": "Exclude already-acked messages",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max messages to return (default 50, max 200)",
                    },
                    "tenant_id": {
                        "type": "string",
                        "description": "Tenant scope — explicit non-default tenant id (required at call time)",
                    },
                },
                "required": ["agent_id"],
            },
        ),
        types.Tool(
            name="agent_ack",
            description="MCP gap-3: Acknowledge receipt of a mailbox message (idempotent; cross-tenant or wrong recipient denied).",
            inputSchema={
                "type": "object",
                "properties": {
                    "message_id": {"type": "string", "description": "Message id to ack"},
                    "agent_id": {"type": "string", "description": "Acking agent id"},
                    "tenant_id": {
                        "type": "string",
                        "description": "Tenant scope — explicit non-default tenant id (required at call time)",
                    },
                },
                "required": ["message_id", "agent_id"],
            },
        ),
    ]


def _topic_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="topic_subscribe",
            description="MCP gap-3: Subscribe an agent to pub/sub topics so topic broadcasts appear in agent_inbox.",
            inputSchema={
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string", "description": "Subscribing agent id"},
                    "topics": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Topics to subscribe (idempotent union)",
                    },
                    "tenant_id": {
                        "type": "string",
                        "description": "Tenant scope — explicit non-default tenant id (required at call time)",
                    },
                },
                "required": ["agent_id", "topics"],
            },
        ),
    ]


def _audit_tools() -> list[types.Tool]:
    return [
        # ── MCP Tower gap-4 (issue #928): per-agent verified audit tools ──
        types.Tool(
            name="audit_query",
            description="MCP Tower gap-4 (#928): query the tamper-evident per-agent audit chain — filter by agent/tool/time-window.",
            inputSchema={
                "type": "object",
                "properties": {
                    "tenant_id": {
                        "type": "string",
                        "description": "Tenant scope (required, non-default)",
                    },
                    "agent_id": {"type": "string", "description": "Filter by agent id"},
                    "tool": {"type": "string", "description": "Filter by tool name"},
                    "limit": {
                        "type": "integer",
                        "description": "Max events (default 100, cap 1000)",
                    },
                },
                "required": ["tenant_id"],
            },
        ),
        types.Tool(
            name="audit_verify",
            description="MCP Tower gap-4 (#928): verify hash-chain integrity of the audit trail + anomaly flags (failure-rate → needs-human-review).",
            inputSchema={
                "type": "object",
                "properties": {
                    "tenant_id": {
                        "type": "string",
                        "description": "Tenant scope (required, non-default)",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max events to verify (default 1000, cap 5000)",
                    },
                },
                "required": ["tenant_id"],
            },
        ),
    ]


async def handle_list_tools() -> list[types.Tool]:
    """বাংলা মন্তব্য: এআই এজেন্টের কাছে এভেইলেবল গ্রাফ টুলসগুলোর তালিকা প্রকাশ করবে।"""
    return [
        *_skill_path_tools(),
        *_render_deploy_tools(),
        *_mesh_tools(),
        *_agent_messaging_tools(),
        *_topic_tools(),
        *_audit_tools(),
    ]


async def _audit_chain_append(
    *,
    tenant_id: str,
    tool: str,
    decision: str,
    risk_level: str,
    latency_ms: float,
    agent_id: str,
    client_role: str,
    provider: str,
    args_hash: str,
    result_status: str,
    error: str | None = None,
) -> None:
    """issue #928: প্রতিটি tool call → tamper-evident chain event।

    বাংলা: chain store-এ লেখা ব্যর্থ হলেও tool call নিজে ব্যর্থ হবে না — শুধু
    জোরালো warning (audit path degraded); file log (audit_tool_call) সবসময়
    থাকে, তাই observability হারায় না।
    """
    try:
        await get_audit_chain_store().append(
            tenant_id=tenant_id,
            tool=tool,
            agent_id=agent_id,
            client_role=client_role,
            provider=provider,
            args_hash=args_hash,
            result_status=result_status,
            error=error,
        )
    except Exception as exc:
        logger.warning(
            f"MCP audit-chain append failed for tool '{tool}': {exc}",
            extra={"mcp_audit_chain_degraded": True},
        )


async def _screen_tool_call(name: str, arguments: Any):
    """Tool-call prologue: attribution inputs + policy screen (extracted)."""
    if not arguments:
        arguments = {}

    tenant_id = str(arguments.get("tenant_id") or "").strip()
    # MESH-6 (#926): Tower task-queue tools are platform-level — mesh task-এ
    # কোনো tenant context নেই, তাই এই ৩টি tool tenant check বাইপাস করে
    # (বাকি সব tool-এর জন্য আগের মতোই বাধ্যতামূলক)।
    # MCP Tower gap-3 (#927): agent mailbox tools বাইপাসে নেই — MCPAuditEntry
    # প্রতিটি কলে explicit (non-default) tenant_id চায়, তাই এগুলোও সাধারণ
    # tenant contract মানে (tenant isolation issue #927-এর acceptance criteria)।
    _MESH_PLATFORM_TOOLS = ("mesh_dispatch_task", "mesh_task_status", "mesh_release_task")
    if name not in _MESH_PLATFORM_TOOLS and (not tenant_id or tenant_id == "default"):
        return ( [types.TextContent(type="text", text=json.dumps({"error": "tenant_id is required"}))], None)

    # ── MCP Tower gap-4 (#928): per-agent audit context + args fingerprint ──
    _agent_id = str(arguments.get("agent_id") or "unknown")
    _client_role = str(arguments.get("client_role") or arguments.get("role") or "agent")
    _provider = str(arguments.get("provider") or "unknown")
    _args_hash = args_fingerprint(arguments)
    _result_status = "ok"

    # ── Policy evaluation (Constitution Law #11: Think Before You Act) ──
    # বাংলা (P1-7): dynamic overlay — attribution-এও effective (post-grant) সিদ্ধান্ত।
    decision, risk_level = evaluate_tool_with_dynamic_policy(name, role=_client_role)
    start_time = time.monotonic()

    policy_block = _check_policy(name, role=_client_role)
    if policy_block is not None:
        latency = (time.monotonic() - start_time) * 1000
        _result_status = "policy_blocked"
        audit_tool_call(
            name,
            decision,
            risk_level,
            latency_ms=latency,
            error="policy_blocked",
            tenant_id=tenant_id,
            agent_id=_agent_id,
            client_role=_client_role,
            provider=_provider,
            args_hash=_args_hash,
            result_status=_result_status,
        )
        await _audit_chain_append(
            tenant_id=tenant_id,
            tool=name,
            decision=decision,
            risk_level=risk_level,
            latency_ms=latency,
            agent_id=_agent_id,
            client_role=_client_role,
            provider=_provider,
            args_hash=_args_hash,
            result_status=_result_status,
            error="policy_blocked",
        )
        logger.warning(f"MCP tool '{name}' blocked by policy: {risk_level}")
        return ( [types.TextContent(type="text", text=json.dumps(policy_block, indent=2))], None)

    return None, (
        tenant_id,
        _agent_id,
        _client_role,
        _provider,
        _args_hash,
        _result_status,
        decision,
        risk_level,
        start_time,
    )


async def _call_render_deploy_preflight(arguments, name: Any, tenant_id: Any):
    from services.render_account_service import RenderAccountService

    overview = RenderAccountService.get_status_overview()
    return [types.TextContent(type="text", text=json.dumps(overview, indent=2))]


async def _call_render_account_status(arguments, name: Any, tenant_id: Any):
    from services.render_account_service import RenderAccountService

    role = arguments.get("account_role")
    from database.supabase_client import db

    states = db.get_render_account_states(role=role)
    return [types.TextContent(type="text", text=json.dumps(states, indent=2))]


async def _call_refresh_render_account_status(arguments, name: Any, tenant_id: Any):
    from services.render_account_service import RenderAccountService

    role = arguments.get("account_role", "")
    force = bool(arguments.get("force", False))
    result = RenderAccountService.refresh_account_status(
        account_role=role, force=force, manual_by="mcp_tool"
    )
    return [types.TextContent(type="text", text=json.dumps(result, indent=2))]


async def _call_skill_dependencies(arguments, name: Any, tenant_id: Any):
    # ডাটাবেস সেশন বা মক ডেটা থেকে কনটেক্সট গ্যাদারিং
    if graph_service.dry_run:
        graph_data = {
            "status": "dry-run",
            "nodes": ["Python", "FastAPI", "Redis"],
        }
    else:
        async with graph_service.driver.session() as session:
            result = await session.run("MATCH (n:Skill) RETURN n.name AS name LIMIT 50")
            records = await result.data()
            graph_data = {"nodes": [r["name"] for r in records]}

    return [
        types.TextContent(
            type="text",
            text=f"SupremeAI Skills Graph Context:\n{json.dumps(graph_data, indent=2)}",
        )
    ]


async def _call_optimal_learning_path(arguments, name: Any, tenant_id: Any):
    start = arguments.get("start_skill")
    end = arguments.get("end_skill")

    path = await graph_service.get_skill_path(start, end)
    return [
        types.TextContent(
            type="text",
            text=f"Optimal execution path from {start} to {end}:\n{' -> '.join(path) if path else 'No path found.'}",
        )
    ]


async def _call_mesh_dispatch_task(arguments, name: Any, tenant_id: Any):
    # MESH-6 (#926): নতুন task Tower queue-তে জমা দাও।
    from core.routing.task_router import get_task_router

    _router = await get_task_router()
    rec = await _router.submit_task(
        task_type=str(arguments.get("task_type") or "custom"),
        title=str(arguments.get("title") or ""),
        payload=arguments.get("payload") or {},
        required_capabilities=arguments.get("required_capabilities") or [],
        target_role=arguments.get("target_role"),
        priority=int(arguments.get("priority", 5)),
    )
    return [
        types.TextContent(
            type="text",
            text=json.dumps({"submitted": rec.task_id, "status": rec.status}, indent=2),
        )
    ]


async def _call_mesh_task_status(arguments, name: Any, tenant_id: Any):
    # MESH-6 (#926): নির্দিষ্ট task বা পুরো queue-র বর্তমান state।
    from core.routing.task_router import get_task_router

    _router = await get_task_router()
    task_id = str(arguments.get("task_id") or "").strip()
    if task_id:
        rec = await _router.get_task(task_id)
        payload_out = rec.model_dump() if rec else {"error": f"task {task_id!r} not found"}
    else:
        payload_out = {
            "stats": await _router.queue_stats(),
            "tasks": [t.model_dump() for t in await _router.list_tasks()],
        }
    return [types.TextContent(type="text", text=json.dumps(payload_out, indent=2))]


async def _call_mesh_release_task(arguments, name: Any, tenant_id: Any):
    # MESH-6 (#926): task cancel/release (operator action)।
    from core.routing.task_router import get_task_router

    _router = await get_task_router()
    task_id = str(arguments.get("task_id") or "").strip()
    rec = await _router.cancel_task(task_id)
    return [
        types.TextContent(
            type="text",
            text=json.dumps({"released": rec.task_id, "status": rec.status}, indent=2),
        )
    ]


async def _call_agent_send(arguments, name: Any, tenant_id: Any):
    # MCP Tower gap-3 (#927): একটি mailbox বার্তা পাঠাও (direct/role/topic)।
    from core.agents.runtime.agent_mailbox import get_agent_mailbox

    _mailbox = await get_agent_mailbox()
    msg = await _mailbox.send(
        from_agent=str(arguments.get("from_agent") or ""),
        to_agent=str(arguments.get("to_agent") or ""),
        tenant_id=tenant_id or "default",
        to_role=arguments.get("to_role"),
        topic=arguments.get("topic"),
        body=arguments.get("body") or {},
        reply_to=arguments.get("reply_to"),
        ttl_seconds=arguments.get("ttl_seconds"),
    )
    return [types.TextContent(type="text", text=json.dumps(msg.model_dump(), indent=2))]


async def _call_agent_inbox(arguments, name: Any, tenant_id: Any):
    # MCP Tower gap-3 (#927): pull-based inbox poll (direct + broadcast)।
    from core.agents.runtime.agent_mailbox import get_agent_mailbox

    _mailbox = await get_agent_mailbox()
    messages = await _mailbox.inbox(
        agent_id=str(arguments.get("agent_id") or ""),
        tenant_id=tenant_id or "default",
        role=arguments.get("role"),
        unread_only=bool(arguments.get("unread_only", False)),
        limit=int(arguments.get("limit") or 50),
    )
    payload_out = {
        "agent_id": arguments.get("agent_id"),
        "tenant_id": tenant_id or "default",
        "count": len(messages),
        "messages": [m.model_dump() for m in messages],
    }
    return [types.TextContent(type="text", text=json.dumps(payload_out, indent=2))]


async def _call_agent_ack(arguments, name: Any, tenant_id: Any):
    # MCP Tower gap-3 (#927): বার্তা ack (idempotent; cross-tenant → error)।
    from core.agents.runtime.agent_mailbox import get_agent_mailbox

    _mailbox = await get_agent_mailbox()
    msg = await _mailbox.ack(
        message_id=str(arguments.get("message_id") or ""),
        agent_id=str(arguments.get("agent_id") or ""),
        tenant_id=tenant_id or "default",
    )
    return [types.TextContent(type="text", text=json.dumps(msg.model_dump(), indent=2))]


async def _call_topic_subscribe(arguments, name: Any, tenant_id: Any):
    # MCP Tower gap-3 (#927): topic pub/sub subscription (idempotent union)।
    from core.agents.runtime.agent_mailbox import get_agent_mailbox

    _mailbox = await get_agent_mailbox()
    topics = await _mailbox.subscribe(
        agent_id=str(arguments.get("agent_id") or ""),
        topics=list(arguments.get("topics") or []),
        tenant_id=tenant_id or "default",
    )
    return [
        types.TextContent(
            type="text",
            text=json.dumps(
                {
                    "status": "ok",
                    "agent_id": arguments.get("agent_id"),
                    "tenant_id": tenant_id or "default",
                    "topics": topics,
                },
                indent=2,
            ),
        )
    ]


async def _call_audit_query(arguments, name: Any, tenant_id: Any):
    # ── MCP Tower gap-4 (#928): per-agent verified audit query ──
    from datetime import datetime

    since_raw = str(arguments.get("since") or "").strip()
    since = datetime.fromisoformat(since_raw) if since_raw else None
    events = await get_audit_chain_store().query(
        tenant_id,
        agent_id=str(arguments.get("agent_id") or "") or None,
        tool=str(arguments.get("tool") or "") or None,
        since=since,
        limit=int(arguments.get("limit") or 100),
    )
    return [
        types.TextContent(
            type="text",
            text=json.dumps(
                {"status": "ok", "count": len(events), "events": events}, indent=2
            ),
        )
    ]


async def _call_audit_verify(arguments, name: Any, tenant_id: Any):
    # ── MCP Tower gap-4 (#928): hash-chain integrity + anomaly flags ──
    report = await get_audit_chain_store().verify(
        tenant_id,
        limit=int(arguments.get("limit") or 1000),
    )
    report["status"] = "ok" if report["chain_intact"] else "TAMPERED"
    return [types.TextContent(type="text", text=json.dumps(report, indent=2))]



async def handle_call_tool(name: str, arguments: dict | None) -> list[types.TextContent]:
    """বাংলা মন্তব্য: এআই এজেন্টের রিকোয়েস্ট অনুযায়ী নির্দিষ্ট গ্রাফ কোয়েরি এক্সিকিউট করে কনটেক্সট রিটার্ন করবে।"""
    _early_result, _screen_ctx = await _screen_tool_call(name, arguments)
    if _early_result is not None:
        return _early_result
    (
        tenant_id,
        _agent_id,
        _client_role,
        _provider,
        _args_hash,
        _result_status,
        decision,
        risk_level,
        start_time,
    ) = _screen_ctx

    try:
        if name == "get_render_deploy_preflight":
            return await _call_render_deploy_preflight(arguments, name=name, tenant_id=tenant_id)

        elif name == "get_render_account_status":
            return await _call_render_account_status(arguments, name=name, tenant_id=tenant_id)

        elif name == "refresh_render_account_status":
            return await _call_refresh_render_account_status(arguments, name=name, tenant_id=tenant_id)

        elif name == "get_skill_dependencies":
            return await _call_skill_dependencies(arguments, name=name, tenant_id=tenant_id)

        elif name == "find_optimal_learning_path":
            return await _call_optimal_learning_path(arguments, name=name, tenant_id=tenant_id)

        elif name == "mesh_dispatch_task":
            return await _call_mesh_dispatch_task(arguments, name=name, tenant_id=tenant_id)

        elif name == "mesh_task_status":
            return await _call_mesh_task_status(arguments, name=name, tenant_id=tenant_id)

        elif name == "mesh_release_task":
            return await _call_mesh_release_task(arguments, name=name, tenant_id=tenant_id)

        elif name == "agent_send":
            return await _call_agent_send(arguments, name=name, tenant_id=tenant_id)

        elif name == "agent_inbox":
            return await _call_agent_inbox(arguments, name=name, tenant_id=tenant_id)

        elif name == "agent_ack":
            return await _call_agent_ack(arguments, name=name, tenant_id=tenant_id)

        elif name == "topic_subscribe":
            return await _call_topic_subscribe(arguments, name=name, tenant_id=tenant_id)

        elif name == "audit_query":
            return await _call_audit_query(arguments, name=name, tenant_id=tenant_id)

        elif name == "audit_verify":
            return await _call_audit_verify(arguments, name=name, tenant_id=tenant_id)
        else:
            raise ValueError(f"Unknown MCP tool: {name}")

    except Exception as e:
        _result_status = "error"
        logger.error(f"MCP Server execution error: {e}")
        return [types.TextContent(type="text", text=f"Error gathering graph context: {e!s}")]
    finally:
        # ── Audit logging (Constitution Law #19: Observable) ──
        latency = (time.monotonic() - start_time) * 1000
        audit_tool_call(
            name,
            decision,
            risk_level,
            latency_ms=latency,
            tenant_id=tenant_id,
            agent_id=_agent_id,
            client_role=_client_role,
            provider=_provider,
            args_hash=_args_hash,
            result_status=_result_status,
        )
        # ── MCP Tower gap-4 (#928): tamper-evident chain event (awaited) ──
        await _audit_chain_append(
            tenant_id=tenant_id,
            tool=name,
            decision=decision,
            risk_level=risk_level,
            latency_ms=latency,
            agent_id=_agent_id,
            client_role=_client_role,
            provider=_provider,
            args_hash=_args_hash,
            result_status=_result_status,
        )


# বাংলা মন্তব্য (prod-audit P1-9): SDK অনুযায়ী handler registration — পুরনো SDK হলে
# decorator পথ, নতুন SDK (mcp>=1.30) হলে add_request_handler পথ (memory server-এর মতোই)।
if hasattr(app, "list_tools") and hasattr(app, "call_tool"):
    app.list_tools()(handle_list_tools)
    app.call_tool()(handle_call_tool)
else:

    async def _handle_list_tools(*_args, **_kwargs):
        return types.ListToolsResult(tools=await handle_list_tools())

    async def _handle_call_tool(*args, **kwargs):
        request = args[0] if args else kwargs.get("request")
        params = getattr(request, "params", None)
        tool_name = getattr(params, "name", "") if params is not None else ""
        tool_args = (getattr(params, "arguments", None) or {}) if params is not None else {}
        content = await handle_call_tool(tool_name, tool_args)
        return types.CallToolResult(content=content)

    # add_request_handler(method, params_type, handler) — SDK 1.30+ signature
    app.add_request_handler("tools/list", types.ListToolsRequest, _handle_list_tools)
    app.add_request_handler("tools/call", types.CallToolRequest, _handle_call_tool)


async def main():
    # Stdio ট্রান্সপোর্টের মাধ্যমে সার্ভারটি রান করানো (Standard Input/Output)
    from mcp.server.stdio import stdio_server

    logger.info("Starting SupremeAI MCP Graph Server over Stdio...")
    async with stdio_server() as (read_stream, write_server):
        await app.run(read_stream, write_server, app.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
