"""Plan 2.2: gateway embeddings provider=brain → core /v1/brain/embed.

বাংলা: opt-in semantic provider; brain ব্যর্থ হলে hashed-local-এ silent
fallback নয় (vector-space mixing নিষেধ) — সৎ EmbeddingProviderError (502)।
wire-এ model = brain সার্ভিস যে মডেল সত্যিই সার্ভ করলো।
"""

from __future__ import annotations

import pytest
from gateway.service import embeddings as emb


class _FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeClient:
    """Minimal httpx.AsyncClient stand-in recording the last request."""

    last_url = None
    last_json = None
    responder = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None, params=None):
        type(self).last_url = url
        type(self).last_json = json
        return type(self).responder(url, json)


@pytest.fixture
def brain_env(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_EMBEDDINGS_PROVIDER", "brain")
    monkeypatch.setenv("SUPREMEAI_BRAIN_EMBED_URL", "http://brain.test/v1/brain/embed")
    monkeypatch.setattr("httpx.AsyncClient", _FakeClient)


@pytest.mark.asyncio
async def test_brain_provider_happy_path_wire_honesty(brain_env):
    _FakeClient.responder = lambda url, body: _FakeResponse(
        200,
        {
            "embeddings": [[0.1, 0.2], [0.3, 0.4]],
            "model": "intfloat/multilingual-e5-small",
            "dim": 2,
            "count": 2,
        },
    )
    outcome = await emb.embed_texts(["বাংলা বাক্য", "second sentence"])
    assert outcome.provider == "brain"
    assert outcome.model == "intfloat/multilingual-e5-small"  # served model, not requested label
    assert outcome.vectors == [[0.1, 0.2], [0.3, 0.4]]
    assert outcome.degraded is False

    wire = emb.build_response(outcome, "float")
    assert wire["model"] == "intfloat/multilingual-e5-small"
    assert wire["supremeai"] == {"engine": "brain", "dimensions": 2, "degraded": False}
    assert _FakeClient.last_url == "http://brain.test/v1/brain/embed"
    assert _FakeClient.last_json["texts"][0] == "বাংলা বাক্য"


@pytest.mark.asyncio
async def test_brain_failure_is_honest_error_never_local_fallback(brain_env):
    _FakeClient.responder = lambda url, body: _FakeResponse(503, {"detail": "down"})
    with pytest.raises(emb.EmbeddingProviderError):
        await emb.embed_texts(["hello"])


@pytest.mark.asyncio
async def test_brain_unconfigured_url_is_honest_error(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_EMBEDDINGS_PROVIDER", "brain")
    monkeypatch.delenv("SUPREMEAI_BRAIN_EMBED_URL", raising=False)
    monkeypatch.delenv("SUPREMEAI_CORE_URL", raising=False)
    with pytest.raises(emb.EmbeddingProviderError):
        await emb.embed_texts(["hello"])


@pytest.mark.asyncio
async def test_brain_malformed_payload_is_honest_error(brain_env):
    _FakeClient.responder = lambda url, body: _FakeResponse(200, {"embeddings": [[0.1]]})
    with pytest.raises(emb.EmbeddingProviderError):  # wrong batch size (2 texts, 1 vector)
        await emb.embed_texts(["one", "two"])


def test_core_url_derives_brain_embed_path(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_CORE_URL", "http://core.test:8000/")
    monkeypatch.delenv("SUPREMEAI_BRAIN_EMBED_URL", raising=False)
    assert emb._brain_embed_url() == "http://core.test:8000/v1/brain/embed"


def test_semantic_model_name_still_requires_opt_in(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_EMBEDDINGS_PROVIDER", "local")
    with pytest.raises(ValueError, match="requires the semantic"):
        emb._resolve_provider("text-embedding-004")
    monkeypatch.setenv("SUPREMEAI_EMBEDDINGS_PROVIDER", "brain")
    provider, _ = emb._resolve_provider("text-embedding-004")
    assert provider == "brain"
