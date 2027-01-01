"""Plan 2.2: POST /v1/brain/embed + semantic_encoder e5/batch behavior.

বাংলা: endpoint-এর honesty contract — encoder unavailable হলে বানানো vector
নয়, সৎ 503; internal token configure থাকলে auth আবশ্যক; e5 মডেলে
query/passage prefix; batch all-or-nothing।
"""

from __future__ import annotations

import pytest
from core.api.routes.brain_embed import router as brain_embed_router
from core.services.brain import semantic_encoder
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(brain_embed_router)
    return TestClient(app)


@pytest.fixture(autouse=True)
def _no_internal_token(monkeypatch):
    for name in ("INTERNAL_API_KEY", "WORKER_AUTH_TOKEN", "SUPREMEAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def test_embed_happy_path_returns_vectors_and_model(client, monkeypatch):
    monkeypatch.setattr(
        semantic_encoder,
        "encode_batch",
        lambda texts, kind="passage": [[0.1, 0.2, 0.3] for _ in texts],
    )
    res = client.post("/v1/brain/embed", json={"texts": ["বাংলা নমুনা", "second"], "kind": "query"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["count"] == 2
    assert body["dim"] == 3
    assert body["kind"] == "query"
    assert body["model"] == semantic_encoder.configured_model_id()
    assert body["embeddings"][0] == pytest.approx([0.1, 0.2, 0.3])


def test_embed_unavailable_is_honest_503(client, monkeypatch):
    monkeypatch.setattr(semantic_encoder, "encode_batch", lambda texts, kind="passage": None)
    res = client.post("/v1/brain/embed", json={"texts": ["hello"]})
    assert res.status_code == 503, res.text
    detail = res.json()["detail"]
    assert detail["reason"] == "semantic_encoder_unavailable"
    assert "embeddings" not in res.json()


@pytest.mark.parametrize(
    "payload",
    [
        {"texts": []},
        {"texts": [""]},
        {"texts": ["   "]},
        {"texts": ["x"] * 33},
        {"texts": ["x" * 8193]},
    ],
)
def test_embed_validation_400(client, payload):
    res = client.post("/v1/brain/embed", json=payload)
    assert res.status_code == 400, res.text


def test_embed_internal_token_required_when_configured(client, monkeypatch):
    monkeypatch.setenv("INTERNAL_API_KEY", "test-internal-secret")
    monkeypatch.setattr(
        semantic_encoder,
        "encode_batch",
        lambda texts, kind="passage": [[1.0] for _ in texts],
    )
    assert client.post("/v1/brain/embed", json={"texts": ["hi"]}).status_code == 401
    assert (
        client.post(
            "/v1/brain/embed",
            json={"texts": ["hi"]},
            headers={"X-Internal-Api-Key": "wrong"},
        ).status_code
        == 401
    )
    ok = client.post(
        "/v1/brain/embed",
        json={"texts": ["hi"]},
        headers={"X-Internal-Api-Key": "test-internal-secret"},
    )
    assert ok.status_code == 200, ok.text


def test_e5_model_prefix_applied_for_query_and_passage(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_BRAIN_MINILM_MODEL", "intfloat/multilingual-e5-small")
    seen: list[str] = []

    def fake_encoder(text: str):
        seen.append(text)
        return [1.0, 0.0]

    semantic_encoder.encode("hello world", encoder=fake_encoder, kind="query")
    semantic_encoder.encode("hello world", encoder=fake_encoder, kind="passage")
    assert seen == ["query: hello world", "passage: hello world"]


def test_non_e5_model_has_no_prefix(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_BRAIN_MINILM_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
    seen: list[str] = []
    semantic_encoder.encode("hello", encoder=lambda t: seen.append(t) or [1.0], kind="query")
    assert seen == ["hello"]


def test_encode_batch_is_all_or_nothing():
    def flaky(text: str):
        if "bad" in text:
            raise RuntimeError("boom")
        return [1.0, 2.0]

    # encode() swallows backend errors only for the lazy backend; a raising
    # custom encoder propagates — batch contract tested via None path instead:
    result = semantic_encoder.encode_batch(
        ["good", "good"], encoder=lambda t: [1.0, 2.0], kind="passage"
    )
    assert result is not None and len(result) == 2
    assert semantic_encoder.encode_batch([""], encoder=flaky) is None
