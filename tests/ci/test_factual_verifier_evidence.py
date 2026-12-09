"""Retrieval নয় entailment: search বা RAG hit অযাচাইকৃত থাকে।"""
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.factual_verifier import FactualVerifier


@pytest.fixture
def verifier():
    obj = FactualVerifier.__new__(FactualVerifier)
    obj._ddgs = None
    obj.local_rag = None
    return obj


def assert_unverified(result, sources):
    assert result["is_verified"] is False
    assert result["confidence"] == 0.0
    assert result["sources"] == sources
    assert result["supporting_sources"] == []
    assert result["evidence_status"] == "retrieved_unverified"


@pytest.mark.asyncio
@pytest.mark.parametrize("claim", [
    "Two plus two equals five",
    "Paris is in France and Paris is not in France",
    'Alice said "the sky is blue" but Bob disagrees',
    "Paris is in France",
])
@pytest.mark.parametrize("href", ["https://example.org/unrelated", ""])
async def test_injected_hit_is_not_entailment(verifier, claim, href):
    verifier._ddgs = SimpleNamespace(text=lambda *args, **kwargs: iter([{"href": href}]))
    result = await verifier.verify_with_web_search(claim)
    assert_unverified(result, [href] if href else [])


@pytest.mark.asyncio
async def test_regular_search_branch(verifier, monkeypatch):
    monkeypatch.setitem(sys.modules, "core.search", SimpleNamespace(web_search=lambda *a, **k: [{"url": "https://example.org/x"}, {}]))
    result = await verifier.verify_with_web_search("claim")
    assert_unverified(result, ["https://example.org/x"])


@pytest.mark.asyncio
async def test_local_rag_retrieval_and_no_matches(verifier, monkeypatch):
    verifier.local_rag = SimpleNamespace(semantic_search=lambda claim: {"matches": [{"title": "unrelated"}, {}]})
    assert_unverified(verifier.verify_with_local_rag("claim"), ["unrelated"])
    monkeypatch.setitem(sys.modules, "core.search", SimpleNamespace(web_search=lambda *a, **k: []))
    assert_unverified(await verifier.verify_with_web_search("claim"), ["unrelated"])
    verifier.local_rag = SimpleNamespace(semantic_search=lambda claim: {"matches": []})
    assert verifier.verify_with_local_rag("claim")["confidence"] == 0.0


@pytest.mark.asyncio
async def test_abstract_is_not_entailment(verifier, monkeypatch):
    monkeypatch.setitem(sys.modules, "core.search", SimpleNamespace(web_search=lambda *a, **k: []))
    response = SimpleNamespace(status_code=200, json=lambda: {"AbstractText": "Unrelated", "AbstractURL": "https://example.org/abstract"})
    context = SimpleNamespace(__aenter__=AsyncMock(return_value=SimpleNamespace(get=AsyncMock(return_value=response))), __aexit__=AsyncMock(return_value=False))
    # Special methods must be on the type for async with.
    class Client:
        __aenter__ = context.__aenter__
        __aexit__ = context.__aexit__
    monkeypatch.setattr("core.factual_verifier.httpx.AsyncClient", lambda **kwargs: Client())
    result = await verifier.verify_with_web_search("claim")
    assert_unverified(result, ["https://example.org/abstract"])


def test_rag_error_remains_unverified(verifier):
    def fail(claim):
        raise RuntimeError("unavailable")
    verifier.local_rag = SimpleNamespace(semantic_search=fail)
    result = verifier.verify_with_local_rag("claim")
    assert result["method"] == "rag_error"
    assert not result["is_verified"]
    assert result["confidence"] == 0.0
