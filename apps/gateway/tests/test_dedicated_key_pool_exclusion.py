"""#1506 A2: dedicated keys (``*_MONITOR``) must never join the shared chat pool.

বাংলা: GROQ_API_KEY_DEPLOYMENT_MONITOR আগে wildcard suffix-scan দিয়ে সাধারণ chat
pool-এ ঢুকে ইউজার ট্রাফিকের সাথে কোটা ভাগ করত। এই টেস্ট দুই pool-পথই লক করে।
"""

from __future__ import annotations

import asyncio
import os

import pytest

from gateway import provider_chain
from gateway.config import Endpoint
from gateway.service.adaptive_routing import is_shared_pool_key_env
from gateway.service.pool import ProviderKeyPool

MONITOR = "gsk_monitor_dedicated_key_000001"
SHARED = ("gsk_shared_key_aaaaaaaaaaaa01", "gsk_shared_key_bbbbbbbbbbbb02")


@pytest.fixture
def groq_env(monkeypatch):
    for name in list(os.environ):
        if name.upper().startswith(("GROQ_", "SUPREMEAI_PROVIDER_")):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GROQ_API_KEY", SHARED[0])
    monkeypatch.setenv("GROQ_API_KEY_2", SHARED[1])
    monkeypatch.setenv("GROQ_API_KEY_DEPLOYMENT_MONITOR", MONITOR)
    monkeypatch.setenv("GROQ_API_KEY_MODEL", "llama-3.1-8b-instant-config")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("GROQ_API_KEY", True),
        ("GROQ_API_KEY_2", True),
        ("GROQ_API_KEY_11", True),
        ("GROQ_API_KEY_DEPLOYMENT_MONITOR", False),
        ("groq_api_key_deployment_monitor", False),
        ("GEMINI_API_KEY_MONITOR", False),
        ("GROQ_API_KEY_MODEL", False),
        ("GROQ_API_KEY_BASE_URL", False),
        ("OPENROUTER_API_KEY_URL", False),
    ],
)
def test_is_shared_pool_key_env(name: str, expected: bool) -> None:
    assert is_shared_pool_key_env(name) is expected


def test_provider_key_pool_skips_dedicated_monitor_key(groq_env) -> None:
    pool = ProviderKeyPool("groq", ["GROQ_API_KEY"])
    keys = {slot.key for slot in pool.slots}
    assert keys == set(SHARED)
    assert MONITOR not in keys


class _Resp:
    status_code = 429
    headers: dict = {}
    content = b'{"error": "rate limited"}'


class _RecordingClient:
    def __init__(self) -> None:
        self.keys: list[str] = []

    async def post(self, url, json=None, headers=None, timeout=None):
        self.keys.append(headers["Authorization"].removeprefix("Bearer "))
        return _Resp()


def test_provider_chain_never_sends_dedicated_monitor_key(groq_env, monkeypatch) -> None:
    client = _RecordingClient()
    monkeypatch.setattr(provider_chain, "_http_client", lambda: client)
    endpoint = Endpoint(provider="groq", model="llama-3.1-8b-instant")
    asyncio.run(provider_chain._default_attempt(endpoint, b'{"messages": []}'))
    assert client.keys, "shared keys should still be tried"
    assert set(client.keys) <= set(SHARED)
    assert MONITOR not in client.keys
