"""MCP Control Tower bridge tools — fail-closed safety + result parsing.

Unit-level only: ``_call_tower_tool`` is monkeypatched so no network is needed.
These tests pin the safety guarantees the governed chat ReAct loop relies on
when it reaches the Tower via ``mcp_tower_invoke``.
"""

import asyncio
import json

import pytest

from core.tools import agent_tools as at


def test_invoke_refuses_destructive_by_name():
    out = asyncio.run(at.mcp_tower_invoke("render_restart_service", {"id": "x"}))
    assert out.startswith("Refused"), out


def test_invoke_refuses_confirm_true():
    out = asyncio.run(at.mcp_tower_invoke("github_push_file", {"x": 1}, confirm=True))
    assert out.startswith("Refused") and "confirm" in out.lower(), out


def test_invoke_refuses_meta_recursion():
    out = asyncio.run(at.mcp_tower_invoke("tower_invoke", {"tool": "x"}))
    assert out.startswith("Refused") and "meta" in out.lower(), out


def test_invoke_passes_through_to_tower(monkeypatch):
    captured = {}

    async def fake_call(name, arguments=None):
        captured["name"] = name
        captured["args"] = arguments
        return {"ok": True, "echo": arguments}

    monkeypatch.setattr(at, "_call_tower_tool", fake_call)
    out = asyncio.run(at.mcp_tower_invoke("github.read_file", {"path": "a/b.py"}))
    assert captured["name"] == "tower_invoke"
    assert captured["args"]["tool"] == "github.read_file"
    assert captured["args"]["confirm"] is False
    assert captured["args"]["arguments"]["path"] == "a/b.py"
    assert json.loads(out)["echo"]["arguments"]["path"] == "a/b.py"


def test_catalog_and_describe_format(monkeypatch):
    async def fake_call(name, arguments=None):
        return {"tool": name, "arguments": arguments}

    monkeypatch.setattr(at, "_call_tower_tool", fake_call)
    cat = asyncio.run(at.mcp_tower_catalog("github"))
    assert isinstance(json.loads(cat), dict)
    desc = asyncio.run(at.mcp_tower_describe("github.read_file"))
    assert json.loads(desc)["tool"] == "tower_describe"


def test_unconfigured_tower_is_honest(monkeypatch):
    async def boom(name, arguments=None):
        raise RuntimeError("MCP Tower URL not configured")

    monkeypatch.setattr(at, "_call_tower_tool", boom)
    out = asyncio.run(at.mcp_tower_invoke("github.read_file", {}))
    assert "Tower invocation failed" in out
