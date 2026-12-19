"""বাংলা: পুরোনো PR থেকে শুধু প্রমাণিত honesty ও IDE fallback আচরণ উদ্ধার।"""
from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.factual_verifier import FactualVerifier
from core.routing.intent_router_v2 import intent_router_v2


@pytest.mark.asyncio
@pytest.mark.parametrize("claim", [
    "Paris is the capital of France",
    "Paris is the capital of France but Paris is not the capital of France",
    "An unsupported factual claim",
])
async def test_no_fabricated_verification_without_evidence(monkeypatch, claim):
    # বাংলা: আসল fallback method চালাই, সব external source deterministic ও offline।
    verifier = FactualVerifier.__new__(FactualVerifier)
    verifier._ddgs = None
    verifier.local_rag = None
    search = MagicMock(return_value=[])
    monkeypatch.setitem(sys.modules, "core.search", SimpleNamespace(web_search=search))
    response = SimpleNamespace(status_code=200, json=dict)
    client = MagicMock()
    client.get = AsyncMock(return_value=response)
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=client)
    context.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr("core.factual_verifier.httpx.AsyncClient", lambda **kw: context)

    result = await verifier.verify_with_web_search(claim)

    assert result["is_verified"] is False
    assert result["confidence"] == 0.0
    assert result["sources"] == []
    assert result["supporting_sources"] == []
    assert result["method"] == "unverified_fallback"
    search.assert_called_once_with(claim, max_results=3)
    client.get.assert_awaited_once()


@pytest.mark.asyncio
async def test_real_search_evidence_path_is_preserved():
    verifier = FactualVerifier.__new__(FactualVerifier)
    verifier.local_rag = None
    verifier._ddgs = SimpleNamespace(text=lambda *a, **kw: iter([{"href": "https://example.com/evidence"}]))
    result = await verifier.verify_with_web_search("Paris and France")
    assert result["method"] == "duckduckgo_ddgs"
    assert result["sources"] == ["https://example.com/evidence"]
    assert result["supporting_sources"] == []
    assert result["is_verified"] is False
    assert result["confidence"] == 0.0


@pytest.mark.parametrize("prompt,expected", [
    ("editor dekhao full", "ide_open"),
    ("EDITOR DEKHAO FULL", "ide_open"),
    ("please editor dekhao", "ide_open"),
    ("hello kemon acho", "chat"),
    ("thanks bro", "chat"),
    ("myeditor dekhaox", "chat"),
    ("show editor", "ide_open"),
    ("video edit koro", "video_edit"),
])
def test_bounded_banglish_ide_fallback(prompt, expected):
    result = intent_router_v2._route_regex(prompt)
    assert result.action_type == expected
    if expected == "ide_open":
        assert result.requires_confirmation is False
        assert result.target_module == "ide"
