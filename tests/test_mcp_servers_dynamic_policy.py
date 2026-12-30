"""Python MCP servers (tools/mcp + memory/mcp) dynamic-policy wiring (plan P1-7).

বাংলা (২০২৬-১২-৩০): দুই server-ই static ``evaluate_tool`` থেকে DB-backed
``evaluate_tool_with_dynamic_policy``-এ গেছে — admin-এর role→tool grant
(~15s TTL) এই server-গুলোতেও প্রযোজ্য, deploy ছাড়া। Hermetic: evaluator
monkeypatch করে _check_policy-এর wiring যাচাই (DB/network নেই)।
"""

from __future__ import annotations

import pytest

pytest.importorskip("mcp")

import importlib


@pytest.fixture(scope="module")
def tools_server():
    return importlib.import_module("core.tools.mcp.mcp_server")


@pytest.fixture(scope="module")
def memory_server():
    return importlib.import_module("core.memory.mcp_server")


def _fake_evaluator(decision, risk):
    def _eval(name, role="", client_id="", grants=None):
        _eval.calls.append((name, role))
        return decision, risk

    _eval.calls = []
    return _eval


@pytest.mark.parametrize("server_fixture", ["tools_server", "memory_server"])
def test_check_policy_uses_dynamic_evaluator_with_role(request, server_fixture, monkeypatch):
    server = request.getfixturevalue(server_fixture)
    fake = _fake_evaluator("DENY", "R3")
    monkeypatch.setattr(server, "evaluate_tool_with_dynamic_policy", fake)
    block = server._check_policy("some_tool", role="agent")
    assert block is not None and block["tool"] == "some_tool"
    assert fake.calls == [("some_tool", "agent")], "role must reach the dynamic evaluator"


@pytest.mark.parametrize("server_fixture", ["tools_server", "memory_server"])
def test_check_policy_allows_when_dynamic_allows(request, server_fixture, monkeypatch):
    server = request.getfixturevalue(server_fixture)
    monkeypatch.setattr(server, "evaluate_tool_with_dynamic_policy", _fake_evaluator("ALLOW", "R1"))
    assert server._check_policy("some_tool", role="agent") is None


@pytest.mark.parametrize("server_fixture", ["tools_server", "memory_server"])
def test_default_policy_role_env_override(request, server_fixture, monkeypatch):
    server = request.getfixturevalue(server_fixture)
    monkeypatch.delenv("MCP_SERVER_POLICY_ROLE", raising=False)
    assert server._default_policy_role() == "agent"
    monkeypatch.setenv("MCP_SERVER_POLICY_ROLE", "admin")
    assert server._default_policy_role() == "admin"
    # explicit role argument wins over the default
    fake = _fake_evaluator("ALLOW", "R0")
    monkeypatch.setattr(server, "evaluate_tool_with_dynamic_policy", fake)
    server._check_policy("some_tool", role="supremeadmin")
    assert fake.calls[0][1] == "supremeadmin"
    # no role argument → env default flows through
    fake.calls.clear()
    server._check_policy("some_tool")
    assert fake.calls[0][1] == "admin"
