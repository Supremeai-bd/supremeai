"""MCPRegistryClient — official MCP SDK transport (২০২৬-১২-২৯ audit Cat7 P1)।

আগে discovery/execute guessed REST endpoint-এ httpx মারতো
(``GET {url}/mcp/tools``) — কোনো আসল MCP server-এ তা চলত না। এখন
``mcp`` SDK-এর ``ClientSession.list_tools()/call_tool()`` ব্যবহার হয়
(ControlTowerClient-এর একই streamable-HTTP pattern)। টেস্ট SDK session
fake করে transport-agnostic আচরণ লক করে: domain-tag ফিল্টার, fallback,
SSRF ব্লক।
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.mcp_runtime.mcp_client import MCPRegistryClient


class _FakeTool:
    def __init__(self, name, tags=None):
        self.name = name
        self.description = f"tool {name}"
        self.inputSchema = {"type": "object"}
        self.annotations = MagicMock(tags=tags) if tags else None


class _FakeSession:
    """ClientSession-এর async-context fake — list_tools/call_tool সরবরাহ করে।"""

    def __init__(self, tools):
        self._tools = tools
        self.called: list[tuple[str, dict]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def initialize(self):
        return None

    async def list_tools(self):
        return MagicMock(tools=self._tools)

    async def call_tool(self, name, arguments):
        self.called.append((name, arguments))
        return MagicMock(
            structuredContent={"ok": True, "echo": arguments},
            content=[MagicMock(type="text", text="done")],
        )


def _sdk_session_factory(tools, captured):
    """streamable_http_client fake: (read, write) tuple দেয়, session ধরে রাখে।"""

    session = _FakeSession(tools)
    captured["session"] = session

    class _Ctx:
        async def __aenter__(self):
            return (MagicMock(), MagicMock())

        async def __aexit__(self, *exc):
            return False

    def _factory(url, **_kw):
        captured["url"] = url
        return _Ctx()

    return _factory


@pytest.mark.anyio
async def test_mcp_client_fallback_when_no_servers_respond(monkeypatch):
    c = MCPRegistryClient()
    monkeypatch.setattr(
        "core.mcp_runtime.mcp_client.MCPSecurityGuard.is_safe_url", lambda url, enforce_https: True
    )
    captured: dict = {}

    def _boom(url, **_kw):
        raise RuntimeError("net down")

    with patch("core.mcp_runtime.mcp_client.settings", MagicMock(mcp_server_urls=[])):
        with patch(
            "mcp.client.streamable_http.streamable_http_client", side_effect=_boom
        ), patch("mcp.client.sse.sse_client", side_effect=_boom):
            # কোনো server URL নেই → transport-ই ডাকা হয় না, সরাসরি fallback
            tools = await c.discover_tools(domain="research_analysis")

    assert tools
    assert "web_search" in tools


@pytest.mark.anyio
async def test_mcp_client_filters_by_domain_tags(monkeypatch):
    c = MCPRegistryClient()
    monkeypatch.setattr(
        "core.mcp_runtime.mcp_client.MCPSecurityGuard.is_safe_url", lambda url, enforce_https: True
    )

    fake_tools = [
        _FakeTool("t1", tags=["research_analysis"]),
        _FakeTool("t2", tags=["code_generation"]),
    ]
    captured: dict = {}

    with patch("core.mcp_runtime.mcp_client.settings", MagicMock(mcp_server_urls=["https://srv1"])):
        with patch(
            "mcp.client.streamable_http.streamable_http_client",
            side_effect=_sdk_session_factory(fake_tools, captured),
        ), patch(
            "mcp.client.session.ClientSession",
            side_effect=lambda read, write: captured["session"],
        ):
            tools = await c.discover_tools(domain="research_analysis")

    assert tools == ["t1"]
    # বাংলা: /mcp suffix একবারই যোগ হয় (double /mcp নয়)
    assert captured["url"] == "https://srv1/mcp"


@pytest.mark.anyio
async def test_connect_and_discover_returns_sdk_tool_dicts(monkeypatch):
    c = MCPRegistryClient()
    monkeypatch.setattr(
        "core.mcp_runtime.mcp_client.MCPSecurityGuard.is_safe_url", lambda url, enforce_https: True
    )
    captured: dict = {}
    fake_tools = [_FakeTool("alpha", tags=["x"]), _FakeTool("beta")]

    with patch(
        "mcp.client.streamable_http.streamable_http_client",
        side_effect=_sdk_session_factory(fake_tools, captured),
    ), patch(
        "mcp.client.session.ClientSession",
        side_effect=lambda read, write: captured["session"],
    ):
        tools = await c.connect_and_discover("https://srv.example")

    assert [t["name"] for t in tools] == ["alpha", "beta"]
    assert tools[0]["tags"] == ["x"]
    assert tools[0]["inputSchema"] == {"type": "object"}


@pytest.mark.anyio
async def test_connect_and_discover_blocks_unsafe_url(monkeypatch):
    c = MCPRegistryClient()
    monkeypatch.setattr(
        "core.mcp_runtime.mcp_client.MCPSecurityGuard.is_safe_url",
        lambda url, enforce_https: False,
    )
    with pytest.raises(ValueError, match="blocked"):
        await c.connect_and_discover("http://169.254.169.254/latest/meta-data")
