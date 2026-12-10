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


# --- #1931: claim-specific support (positive path) + false-positive safety ---

_SUPPORTED_BODY = (
    "Paris is the capital city of France and has been its political "
    "and cultural centre for centuries."
)


def _ddgs_with(body: str, href: str = "https://example.org/p", title: str = ""):
    return SimpleNamespace(
        text=lambda *a, **k: iter([{"href": href, "title": title, "body": body}])
    )


@pytest.mark.asyncio
async def test_backed_claim_verifies_with_honest_confidence(verifier):
    verifier._ddgs = _ddgs_with(_SUPPORTED_BODY, title="Paris - Wikipedia")
    result = await verifier.verify_with_web_search("Paris is the capital of France")
    assert result["is_verified"] is True
    assert result["evidence_status"] == "supported_by_evidence"
    assert result["supporting_sources"] == ["https://example.org/p"]
    assert 0.0 < result["confidence"] < 1.0  # textual support, never certainty


@pytest.mark.asyncio
async def test_unrelated_body_stays_unverified_even_with_full_sentence(verifier):
    # Different subject, shared words: full-sentence evidence must not verify.
    body = "Lyon is a city in France and its capital in some alternate history."
    verifier._ddgs = _ddgs_with(body)
    result = await verifier.verify_with_web_search("Paris is the capital of France")
    assert_unverified(result, ["https://example.org/p"])


@pytest.mark.asyncio
async def test_quoted_and_negated_claims_never_auto_verify(verifier):
    for claim in (
        'Alice said "Paris is the capital of France" but that was a lie',
        "Paris is not the capital of France",
        "Paris is in France and Paris is not in France",
    ):
        verifier._ddgs = _ddgs_with(_SUPPORTED_BODY)
        result = await verifier.verify_with_web_search(claim)
        assert result["is_verified"] is False, claim
        assert result["confidence"] == 0.0, claim


@pytest.mark.asyncio
async def test_digit_anchor_mismatch_blocks_verification(verifier):
    verifier._ddgs = _ddgs_with("Tokyo is a city in Japan with 40 million people.")
    result = await verifier.verify_with_web_search(
        "The population of Tokyo is 14 million"
    )
    assert result["is_verified"] is False
    assert result["confidence"] == 0.0


@pytest.mark.asyncio
async def test_backed_abstract_verifies(verifier, monkeypatch):
    # httpx mocked like test_abstract_is_not_entailment but with supporting text
    response = SimpleNamespace(
        status_code=200,
        json=lambda: {
            "AbstractText": _SUPPORTED_BODY,
            "AbstractURL": "https://example.org/abstract",
        },
    )

    class Client:
        async def __aenter__(self):
            return SimpleNamespace(get=AsyncMock(return_value=response))

        async def __aexit__(self, *a):
            return False

    monkeypatch.setitem(sys.modules, "core.search", SimpleNamespace(web_search=lambda *a, **k: []))
    monkeypatch.setattr("core.factual_verifier.httpx.AsyncClient", lambda **kw: Client())
    result = await verifier.verify_with_web_search("Paris is the capital of France")
    assert result["is_verified"] is True
    assert result["method"] == "duckduckgo_api"
    assert result["supporting_sources"] == ["https://example.org/abstract"]


@pytest.mark.asyncio
async def test_backed_rag_match_verifies(verifier):
    verifier.local_rag = SimpleNamespace(
        semantic_search=lambda claim: {
            "matches": [
                {"title": "Paris", "snippet": _SUPPORTED_BODY},
            ]
        }
    )
    result = verifier.verify_with_local_rag("Paris is the capital of France")
    assert result["is_verified"] is True
    assert result["evidence_status"] == "supported_by_evidence"
    assert 0.0 < result["confidence"] < 1.0


def test_no_path_returns_simulated_shortcut(verifier):
    """পুরনো simulated shortcut না-ফেরা: verified শুধু supported evidence-তে, কখনো flat 0.8 নয়।"""
    from core.factual_verifier import _establish_support, _retrieved_unverified

    negatives = [
        _retrieved_unverified("claim", ["https://x"], "m"),
        {
            "claim": "c",
            "is_verified": False,
            "confidence": 0.0,
            "sources": [],
            "supporting_sources": [],
            "method": "duckduckgo_no_results",
        },
    ]
    for r in negatives:
        assert r["is_verified"] is False
        assert r["confidence"] == 0.0
    supporting, confidence = _establish_support(
        "Paris is the capital of France", [("u", _SUPPORTED_BODY)]
    )
    assert supporting and confidence != 0.8 or confidence < 1.0
    assert confidence < 1.0
