"""DB-backed authorization for the Core -> MCP Control Tower agent bridge.

বাংলা (audit #2374 / #2060, MCP credentials): Core আজও Tower-কে একটিই shared
``MCP_API_KEY`` দিয়ে ডাকে। শেয়ার্ড কী বদলানো যাবে না (সিদ্ধান্ত: প্রতি-connection
secret নেই), তাই প্রতিটি ``tower_invoke`` কলের আগে Core নিজের DB থেকে যাচাই করে:

1. caller-এর tenant আছে এবং সেটি ``active`` (``mcp_tenants``);
2. tool-এর category (নামের prefix, যেমন ``github_create_pr`` -> ``github``)
   tenant-এর ``allowed_categories``-এ আছে।

Fail-closed: owner না থাকলে, tenant না থাকলে, tenant নিষ্ক্রিয় হলে, অথবা category
অনুমোদিত না হলে কল Tower পর্যন্ত যায় না। এখানে per-client scope (``McpClient.scopes``)
প্রযোজ্য নয় — সেটি বাইরের AI client-এর জন্য; chat agent bridge কোনো client row ব্যবহার করে না।
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from core.monitoring.logging_config import logger


class TowerAuthzDenied(PermissionError):
    """Raised when the DB policy refuses a Tower invocation (fail-closed)."""


@dataclass(frozen=True)
class TenantPolicy:
    tenant_id: str
    status: str
    allowed_categories: tuple[str, ...]


TenantLoader = Callable[[str], Awaitable["TenantPolicy | None"]]


def tool_category(tool: str) -> str:
    """Tower tool name -> category (``github_create_pr`` -> ``github``)."""
    head = (tool or "").strip().lower().split("_", 1)[0]
    return head


async def _load_tenant_policy(tenant_id: str) -> TenantPolicy | None:
    """Read the tenant row from ``mcp_tenants`` (its own short session)."""
    from core.database.session import get_db_session_context
    from core.models.mcp_gateway import McpTenant

    async with get_db_session_context() as session:
        row = await session.get(McpTenant, tenant_id)
        if row is None:
            return None
        return TenantPolicy(
            tenant_id=row.id,
            status=str(row.status or ""),
            allowed_categories=tuple(str(c).lower() for c in (row.allowed_categories or [])),
        )


async def authorize_tower_invoke(
    owner: str,
    tool: str,
    *,
    load_tenant: TenantLoader | None = None,
) -> TenantPolicy:
    """Return the tenant policy when the call may proceed; raise otherwise."""
    tenant_id = (owner or "").strip()
    if not tenant_id or tenant_id == "*":
        _deny(tool, "no tenant context")
    if not (tool or "").strip():
        _deny(tool, "empty tool name")
    loader = load_tenant or _load_tenant_policy  # resolved per call (patchable)
    policy = await loader(tenant_id)
    if policy is None:
        _deny(tool, "tenant is not registered in the MCP gateway")
    if policy.status != "active":
        _deny(tool, f"tenant status is '{policy.status}'")
    category = tool_category(tool)
    if category not in policy.allowed_categories:
        _deny(tool, f"category '{category}' is not allowed for this tenant")
    return policy


def _deny(tool: str, reason: str) -> None:
    logger.warning("[TOWER-AUTHZ] denied tool=%r reason=%s", tool, reason)
    raise TowerAuthzDenied(f"Tower tool '{tool}' denied: {reason}")
