"""#2374 / MCP credentials: DB-backed tenant/category gate on the Core -> Tower bridge."""

from __future__ import annotations

import pytest

from core.mcp_runtime import tower_authz
from core.mcp_runtime.tower_authz import (
    TenantPolicy,
    TowerAuthzDenied,
    authorize_tower_invoke,
    tool_category,
)


def _loader(policy: TenantPolicy | None, calls: list[str] | None = None):
    async def load(tenant_id: str) -> TenantPolicy | None:
        if calls is not None:
            calls.append(tenant_id)
        return policy

    return load


ACTIVE = TenantPolicy(tenant_id="t1", status="active", allowed_categories=("github", "docs"))


def test_tool_category_is_the_name_prefix():
    assert tool_category("github_create_pr") == "github"
    assert tool_category("  Render_Service_List ") == "render"
    assert tool_category("") == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", ["", "   ", "*"])
async def test_missing_or_global_owner_is_refused_without_db(owner):
    calls: list[str] = []
    with pytest.raises(TowerAuthzDenied, match="no tenant context"):
        await authorize_tower_invoke(owner, "github_list_prs", load_tenant=_loader(ACTIVE, calls))
    assert calls == []


@pytest.mark.asyncio
async def test_unregistered_tenant_is_refused():
    with pytest.raises(TowerAuthzDenied, match="not registered"):
        await authorize_tower_invoke("t1", "github_list_prs", load_tenant=_loader(None))


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["suspended", "pending", ""])
async def test_inactive_tenant_is_refused(status):
    policy = TenantPolicy(tenant_id="t1", status=status, allowed_categories=("github",))
    with pytest.raises(TowerAuthzDenied, match="tenant status"):
        await authorize_tower_invoke("t1", "github_list_prs", load_tenant=_loader(policy))


@pytest.mark.asyncio
async def test_category_outside_allowlist_is_refused():
    with pytest.raises(TowerAuthzDenied, match="category 'render' is not allowed"):
        await authorize_tower_invoke("t1", "render_service_list", load_tenant=_loader(ACTIVE))


@pytest.mark.asyncio
async def test_empty_tool_is_refused():
    with pytest.raises(TowerAuthzDenied, match="empty tool name"):
        await authorize_tower_invoke("t1", "  ", load_tenant=_loader(ACTIVE))


@pytest.mark.asyncio
async def test_allowed_category_passes_and_returns_policy():
    policy = await authorize_tower_invoke("t1", "github_list_prs", load_tenant=_loader(ACTIVE))
    assert policy == ACTIVE


@pytest.mark.asyncio
async def test_default_loader_is_used_when_none_given(monkeypatch):
    calls: list[str] = []

    async def fake(tenant_id: str):
        calls.append(tenant_id)
        return ACTIVE

    monkeypatch.setattr(tower_authz, "_load_tenant_policy", fake)
    await authorize_tower_invoke("t1", "docs_search")
    assert calls == ["t1"]


# --- the bridge itself: refuses before any Tower call -----------------------


@pytest.mark.asyncio
async def test_bridge_refuses_without_owner_and_never_calls_tower(monkeypatch):
    from core.tools import agent_tools

    forwarded: list[str] = []

    async def fake_call(name, arguments=None):
        forwarded.append(name)
        return {"ok": True}

    monkeypatch.setattr(agent_tools, "_call_tower_tool", fake_call)
    monkeypatch.setattr(tower_authz, "_load_tenant_policy", _loader(ACTIVE))
    token = agent_tools.CURRENT_TOOL_OWNER.set("")
    try:
        out = await agent_tools.mcp_tower_invoke("github_list_prs", {})
    finally:
        agent_tools.CURRENT_TOOL_OWNER.reset(token)
    assert out.startswith("Refused:")
    assert forwarded == []


@pytest.mark.asyncio
async def test_bridge_forwards_when_tenant_allows(monkeypatch):
    from core.tools import agent_tools

    forwarded: list[str] = []

    async def fake_call(name, arguments=None):
        forwarded.append(name)
        return {"ok": True}

    monkeypatch.setattr(agent_tools, "_call_tower_tool", fake_call)
    monkeypatch.setattr(tower_authz, "_load_tenant_policy", _loader(ACTIVE))
    token = agent_tools.CURRENT_TOOL_OWNER.set("t1")
    try:
        out = await agent_tools.mcp_tower_invoke("github_list_prs", {})
    finally:
        agent_tools.CURRENT_TOOL_OWNER.reset(token)
    assert forwarded == ["tower_invoke"]
    assert "ok" in out


@pytest.mark.asyncio
async def test_bridge_fails_closed_when_authz_store_is_down(monkeypatch):
    from core.tools import agent_tools

    forwarded: list[str] = []

    async def fake_call(name, arguments=None):
        forwarded.append(name)
        return {}

    async def broken(tenant_id: str):
        raise ConnectionError("db down")

    monkeypatch.setattr(agent_tools, "_call_tower_tool", fake_call)
    monkeypatch.setattr(tower_authz, "_load_tenant_policy", broken)
    token = agent_tools.CURRENT_TOOL_OWNER.set("t1")
    try:
        out = await agent_tools.mcp_tower_invoke("github_list_prs", {})
    finally:
        agent_tools.CURRENT_TOOL_OWNER.reset(token)
    assert out.startswith("Refused: Tower authorization is unavailable")
    assert forwarded == []


@pytest.mark.asyncio
async def test_bridge_still_refuses_destructive_before_authz(monkeypatch):
    from core.tools import agent_tools

    calls: list[str] = []
    monkeypatch.setattr(tower_authz, "_load_tenant_policy", _loader(ACTIVE, calls))
    out = await agent_tools.mcp_tower_invoke("github_delete_repo", {})
    assert "destructive" in out
    assert calls == []
