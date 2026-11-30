"""Local agent data tools + /reboot-all — fail-closed safety + happy paths.

Network and filesystem are mocked so this is hermetic: ``httpx.AsyncClient`` is
replaced by a fake that delegates to a per-test ``HANDLER``; the JSONL store and
workspace root are redirected to a tmp dir.
"""

import asyncio
import json

import httpx as _httpx
import pytest

from core.tools import agent_tools as at

# ── httpx fakes ──────────────────────────────────────────────────────────────


class _Resp:
    def __init__(self, status=200, text="", json_data=None):
        self.status_code = status
        self._text = text
        self._json = json_data

    @property
    def text(self):
        return self._text

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise _httpx.HTTPStatusError("bad", request=None, response=self)


class _Client:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, headers=None, params=None):
        return HANDLER(url, headers, params)

    async def post(self, url, headers=None, params=None, **kwargs):
        return HANDLER(url, headers, params)


HANDLER = None


# ── supabase_query ───────────────────────────────────────────────────────────


def test_supabase_query_rejects_bad_table():
    assert "Refused" in asyncio.run(at.supabase_query("../evil"))
    assert "Refused" in asyncio.run(at.supabase_query(""))


def test_supabase_query_unconfigured(monkeypatch):
    monkeypatch.setattr(at.settings, "supabase_url", "")
    assert "not configured" in asyncio.run(at.supabase_query("tasks"))


def test_supabase_query_happy(monkeypatch):
    monkeypatch.setattr(at.settings, "supabase_url", "https://db.example.com")
    monkeypatch.setenv("SUPABASE_KEY", "k")
    captured = {}

    def handler(url, headers, params):
        captured["url"] = url
        captured["params"] = params
        return _Resp(200, json_data=[{"id": 1, "title": "t"}])

    monkeypatch.setattr(at.httpx, "AsyncClient", _Client)
    import sys

    sys.modules[__name__].HANDLER = handler

    out = asyncio.run(
        at.supabase_query("tasks", columns="id,title", filters={"status": "eq.open"}, limit=5)
    )
    assert captured["url"].endswith("/rest/v1/tasks")
    assert json.loads(out)[0]["id"] == 1


# ── web_fetch ────────────────────────────────────────────────────────────────


def test_web_fetch_rejects_non_http():
    assert "Refused" in asyncio.run(at.web_fetch("ftp://example.com"))


def test_web_fetch_happy(monkeypatch):
    def handler(url, headers, params):
        return _Resp(200, text="hello world")

    import sys

    sys.modules[__name__].HANDLER = handler
    monkeypatch.setattr(at.httpx, "AsyncClient", _Client)
    assert "hello" in asyncio.run(at.web_fetch("https://example.com"))


# ── file_read / file_write ──────────────────────────────────────────────────


def test_file_write_read(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_WORKSPACE_ROOT", tmp_path)
    assert "Wrote" in asyncio.run(at.file_write("a.txt", "hi"))
    assert asyncio.run(at.file_read("a.txt")) == "hi"


def test_file_refuses_secret_and_escape(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_WORKSPACE_ROOT", tmp_path)
    assert "Refused" in asyncio.run(at.file_write(".env", "x=1"))
    assert "Refused" in asyncio.run(at.file_write("../escape.txt", "x"))


# ── memory ──────────────────────────────────────────────────────────────────


def test_memory_store_recall(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_agent_data_dir", lambda: tmp_path)
    asyncio.run(at.memory_store("user likes bangla", tags="lang"))
    out = asyncio.run(at.memory_recall("bangla"))
    assert "user likes bangla" in out


# ── tasks ───────────────────────────────────────────────────────────────────


def test_task_create_update(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_agent_data_dir", lambda: tmp_path)
    created = json.loads(asyncio.run(at.task_create("do x")))
    tid = created["id"]
    upd = asyncio.run(at.task_update(tid, status="done", note="finished"))
    assert "done" in upd
    assert "not found" in asyncio.run(at.task_update("task_nope", status="done"))


# ── approval_request ────────────────────────────────────────────────────────


def test_approval_request_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_agent_data_dir", lambda: tmp_path)
    out = json.loads(asyncio.run(at.approval_request("delete prod", risk="R5")))
    assert out["status"] == "pending"
    assert "no action" in out["note"].lower()


# ── /reboot-all (proxy) ─────────────────────────────────────────────────────


def test_reboot_all_restarts_known(monkeypatch):
    from core.api.routes import mcp_tower as mt

    async def _fake_fetch():
        return [{"id": "render-core", "status": "healthy"}]

    monkeypatch.setattr(mt, "_fetch_services", _fake_fetch)

    class _RenderClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **k):
            return _Resp(200, json_data={})

    monkeypatch.setattr(mt.httpx, "AsyncClient", _RenderClient)
    monkeypatch.setenv("RENDER_CORE_SERVICE_ID", "svc_123")
    monkeypatch.setenv("RENDER_API_KEY_1", "key")

    res = asyncio.run(mt.reboot_all({}))
    assert res["total"] >= 1
    assert any(r["serviceId"] == "render-core" for r in res["results"])
    assert any(r["restart_status"] == "accepted" for r in res["results"])
