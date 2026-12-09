"""CI shared embedding: vector contract, failure ও caller wiring offline।"""
from io import BytesIO
import json
from unittest.mock import Mock

import pytest

from scripts.ci import gemini_embedding as embedding
from scripts.ci import ingest_pr_knowledge as ingest
from scripts.ci import kaggle_learning_bridge as kaggle


def test_same_helper_is_used_by_both_ci_callers():
    assert ingest.generate_embedding_gemini is embedding.generate_embedding_gemini
    assert kaggle.generate_embedding_gemini is embedding.generate_embedding_gemini


@pytest.mark.parametrize("dim", [768, 384])
def test_request_contract_and_result(monkeypatch, dim):
    open_url = Mock(return_value=BytesIO(json.dumps({"embedding": {"values": [0.1, 0.2]}}).encode()))
    monkeypatch.setattr(embedding.urllib.request, "urlopen", open_url)
    result = embedding.generate_embedding_gemini("x" * 8100, "fixture-key", dim=dim)
    assert result == [0.1, 0.2]
    req = open_url.call_args.args[0]
    assert open_url.call_args.kwargs == {"timeout": 10}
    assert req.method == "POST"
    assert req.full_url == "https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:embedContent?key=fixture-key"
    assert req.get_header("Content-type") == "application/json"
    assert json.loads(req.data) == {
        "content": {"parts": [{"text": "x" * 8000}]},
        "outputDimensionality": dim,
    }


def test_missing_key_does_not_call_network(monkeypatch):
    open_url = Mock(side_effect=AssertionError("network must not be called"))
    monkeypatch.setattr(embedding.urllib.request, "urlopen", open_url)
    assert embedding.generate_embedding_gemini("example", "") is None
    open_url.assert_not_called()


@pytest.mark.parametrize("failure", [RuntimeError("https://fixture?key=secret-key"), ValueError("secret-key")])
def test_error_is_fail_soft_and_never_logs_key(monkeypatch, capsys, failure):
    monkeypatch.setattr(embedding.urllib.request, "urlopen", Mock(side_effect=failure))
    assert embedding.generate_embedding_gemini("example", "secret-key") is None
    output = capsys.readouterr().err
    assert "Gemini embedding failed" in output
    assert "secret-key" not in output
    assert "https://" not in output


def test_malformed_json_and_missing_vector_fail_soft(monkeypatch):
    monkeypatch.setattr(embedding.urllib.request, "urlopen", Mock(return_value=BytesIO(b"not json")))
    assert embedding.generate_embedding_gemini("example", "fixture") is None
    monkeypatch.setattr(embedding.urllib.request, "urlopen", Mock(return_value=BytesIO(b"{}")))
    assert embedding.generate_embedding_gemini("example", "fixture") is None


def test_kaggle_live_path_forwards_768_and_vector_without_network(monkeypatch):
    engine = kaggle.KaggleLearningEngine(tokens=[], qdrant_url="https://example.invalid", gemini_key="fixture")
    engine.supabase_url = None
    engine.supabase_key = None
    request = Mock(return_value=[0.1, 0.2])
    upsert = Mock(return_value=True)
    monkeypatch.setattr(kaggle, "generate_embedding_gemini", request)
    monkeypatch.setattr(engine, "_upsert_qdrant", upsert)
    assert engine.ingest_into_learning_memory({"experiment": "test", "hypothesis": "x"}) is True
    assert request.call_args.args[1] == "fixture"
    assert request.call_args.kwargs == {"dim": 768}
    assert upsert.call_args.args[0] == "supremeai_memory"
    assert upsert.call_args.args[1]["vector"] == [0.1, 0.2]
    request.reset_mock()
    upsert.reset_mock()
    assert engine.ingest_into_learning_memory({"experiment": "test"}, dry_run=True) is True
    request.assert_not_called()
    upsert.assert_not_called()
