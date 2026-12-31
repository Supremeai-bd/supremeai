#!/usr/bin/env python3
"""tests/ci/test_colab_runner_retry.py — Colab MCP 429/quota retry-এর চুক্তি।

বাংলা: Tiny Brain public twin (#9, 2026-12-31) Colab-এর "Create Runtime"
quota 429-এ একবারেই মারা গিয়েছিল — দুই lane একই quota ভাগ করে। এই টেস্ট পিন
করে: (১) 429-এ backoff retry হয়ে শেষে সফল হয়, (২) Retry-After header থাকলে
সেটাই delay হয়, (৩) persistent 429-এ max attempts-এর পর RuntimeError,
(৪) non-retryable HTTP (400) সাথে সাথে raise করে (retry নয়)।
সব network/time ঘুমানো monkeypatch দিয়ে — sandbox/CI-তে নিরাপদ।
"""

from __future__ import annotations

import email.message
import importlib.util
import io
import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops" / "compute" / "colab_runner.py"


def _load():
    spec = importlib.util.spec_from_file_location("colab_runner", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Resp:
    def __init__(self, payload: dict):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _http_error(code: int, retry_after: str | None = None) -> urllib.error.HTTPError:
    hdrs = email.message.Message()
    if retry_after is not None:
        hdrs["Retry-After"] = retry_after
    return urllib.error.HTTPError(
        "https://colaboratory.googleapis.com/mcp", code, "err", hdrs,
        io.BytesIO(b'{"error":"quota exceeded"}'),
    )


def _wire(monkeypatch, mod, outcomes):
    """outcomes: list of ('raise', exc) | ('ok', payload); শেষ outcome পুনরাবৃত্ত হয়।"""
    calls = {"n": 0}
    sleeps: list[float] = []

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        kind, val = outcomes[min(calls["n"] - 1, len(outcomes) - 1)]
        if kind == "raise":
            raise val
        return _Resp(val)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(mod.time, "sleep", lambda s: sleeps.append(s))
    return calls, sleeps


def test_mcp_call_retries_on_429_then_succeeds(monkeypatch):
    mod = _load()
    calls, sleeps = _wire(monkeypatch, mod, [
        ("raise", _http_error(429)),
        ("raise", _http_error(429)),
        ("ok", {"result": {"ok": True}}),
    ])
    out = mod._mcp_call("tok", "create_runtime", {"requestId": "x"})
    assert out == {"result": {"ok": True}}
    assert calls["n"] == 3
    assert len(sleeps) == 2


def test_mcp_call_honors_retry_after_header(monkeypatch):
    mod = _load()
    calls, sleeps = _wire(monkeypatch, mod, [
        ("raise", _http_error(429, retry_after="7")),
        ("ok", {"result": {"ok": True}}),
    ])
    mod._mcp_call("tok", "create_runtime", {"requestId": "x"})
    assert calls["n"] == 2
    assert sleeps == [7.0]


def test_mcp_call_gives_up_after_max_attempts_on_persistent_429(monkeypatch):
    mod = _load()
    calls, _sleeps = _wire(monkeypatch, mod, [("raise", _http_error(429))])
    with pytest.raises(RuntimeError, match="429"):
        mod._mcp_call("tok", "create_runtime", {"requestId": "x"})
    assert calls["n"] == mod._MCP_MAX_ATTEMPTS


def test_mcp_call_does_not_retry_non_retryable_http(monkeypatch):
    mod = _load()
    calls, sleeps = _wire(monkeypatch, mod, [("raise", _http_error(400))])
    with pytest.raises(RuntimeError, match="400"):
        mod._mcp_call("tok", "create_runtime", {"requestId": "x"})
    assert calls["n"] == 1
    assert sleeps == []

# synchronize-trigger: real-lane run proof (hollow-run bypass)
