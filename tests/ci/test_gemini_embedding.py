"""gemini_embedding — the shared CI embedding transport's fail-soft contract.

This script was on main without a test (test_parity_guard was red because of it).
The behaviours pinned here are the ones callers actually depend on: an absent key
is not an error, the request carries the caller's model/dimension/key, and every
transport failure degrades to ``None`` instead of raising — because this runs
inside CI scripts whose failure mode must be "skip the check", not "explode".
"""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("gemini_embedding", ROOT / "scripts" / "ci" / "gemini_embedding.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_missing_key_is_a_no_op_not_an_error():
    g = _load()
    assert g.generate_embedding_gemini("hello", "") is None
    assert g.generate_embedding_gemini("hello", None) is None  # type: ignore[arg-type]


def test_request_carries_model_dimension_and_caller_key(monkeypatch):
    g = _load()
    seen: dict = {}

    def fake_urlopen(req, timeout=None):
        seen["url"] = req.full_url
        seen["timeout"] = timeout
        seen["payload"] = json.loads(req.data.decode("utf-8"))
        seen["method"] = req.get_method()
        return _FakeResp(json.dumps({"embedding": {"values": [0.1, 0.2]}}).encode())

    monkeypatch.setattr(g.urllib.request, "urlopen", fake_urlopen)
    out = g.generate_embedding_gemini("some text", "KEY123", dim=512)

    assert out == [0.1, 0.2]
    assert "gemini-embedding-001:embedContent" in seen["url"]
    assert "key=KEY123" in seen["url"]
    assert seen["payload"]["outputDimensionality"] == 512
    assert seen["payload"]["content"]["parts"][0]["text"] == "some text"
    assert seen["method"] == "POST"
    assert seen["timeout"] == 10


def test_text_is_truncated_to_8000_chars(monkeypatch):
    """The token budget contract: callers may pass anything, we send 8k max."""
    g = _load()
    seen: dict = {}

    def fake_urlopen(req, timeout=None):
        seen["payload"] = json.loads(req.data.decode("utf-8"))
        return _FakeResp(json.dumps({"embedding": {"values": []}}).encode())

    monkeypatch.setattr(g.urllib.request, "urlopen", fake_urlopen)
    g.generate_embedding_gemini("x" * 20_000, "k")
    assert len(seen["payload"]["content"]["parts"][0]["text"]) == 8000


def test_transport_failure_degrades_to_none_and_does_not_leak_the_key(monkeypatch, capsys):
    g = _load()

    def boom(req, timeout=None):
        raise RuntimeError("connection refused for https://example?key=SECRETKEY")

    monkeypatch.setattr(g.urllib.request, "urlopen", boom)
    assert g.generate_embedding_gemini("t", "SECRETKEY") is None
    err = capsys.readouterr().err
    assert "::warning::" in err
    assert "RuntimeError" in err
    assert "SECRETKEY" not in err, "the exception message (which embeds the key) must not be echoed"


def test_malformed_response_shape_degrades_to_none(monkeypatch):
    g = _load()
    monkeypatch.setattr(
        g.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResp(b'{"unexpected": true}'),
    )
    # `data.get("embedding", {})` → {} → .get("values") → None
    assert g.generate_embedding_gemini("t", "k") is None
