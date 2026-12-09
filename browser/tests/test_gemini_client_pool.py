"""Gemini engine-এর pooled httpx ক্লায়েন্ট — পুনর্ব্যবহার ও প্রক্সি-কী পিন।

বাংলা (#teach): আগে প্রতি ask-এ নতুন httpx.AsyncClient খুলত — প্রতিবার
DNS+TCP+TLS হ্যান্ডশেক। এখন প্রক্সি-কী ধরে পুল করা ক্লায়েন্ট ব্যবহৃত হয়
(ফ্রি — দ্রুত রেসপন্স)। এই টেস্টগুলো সেই পুনর্ব্যবহার পিন করে।
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

# browser/ is a flat-layout service: server.py imports as a top-level module.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server as relay_server  # noqa: E402

_engine_module = sys.modules[relay_server.GeminiCookieEngine.__module__]


def test_pooled_client_is_reused_for_same_proxy():
    async def _go():
        _engine_module._POOLED_CLIENTS.clear()
        async with _engine_module._pooled_client(None) as first:
            async with _engine_module._pooled_client(None) as second:
                assert first is second  # একই ক্লায়েন্ট — নতুন হ্যান্ডশেক নেই
        assert _engine_module._POOLED_CLIENTS.get(None) is first
        await first.aclose()
        _engine_module._POOLED_CLIENTS.clear()

    asyncio.run(_go())


def test_each_proxy_gets_its_own_client():
    async def _go():
        _engine_module._POOLED_CLIENTS.clear()
        async with _engine_module._pooled_client(None) as direct:
            async with _engine_module._pooled_client("http://p1:8080") as via_p1:
                async with _engine_module._pooled_client("http://p1:8080") as via_p1_again:
                    assert via_p1 is via_p1_again
                    assert direct is not via_p1  # প্রক্সি-কী আলাদা ক্লায়েন্ট
        for client in _engine_module._POOLED_CLIENTS.values():
            await client.aclose()
        _engine_module._POOLED_CLIENTS.clear()

    asyncio.run(_go())


def test_pool_is_bounded_lru():
    async def _go():
        _engine_module._POOLED_CLIENTS.clear()
        for i in range(_engine_module._POOLED_MAX + 2):
            async with _engine_module._pooled_client(f"http://p{i}:1"):
                pass
        assert len(_engine_module._POOLED_CLIENTS) <= _engine_module._POOLED_MAX
        for client in _engine_module._POOLED_CLIENTS.values():
            await client.aclose()
        _engine_module._POOLED_CLIENTS.clear()

    asyncio.run(_go())
