"""Quality-guard failover: a degenerate repetition loop must be routed around.

WHY (the user problem): a Bengali story request got a 2xx reply whose body was
"গরু গরু গরু…" for thousands of tokens. HTTP-status-only failover trusted it;
the reply reached users untouched. These tests pin the new contract at every
layer: model cascade (adapter), squad failover (app pool loop), true-stream
pre-emit gate + mid-stream watchdog, and the stealth relay's buffered reply.
"""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest

from gateway.service import app as edge
from gateway.service.app import _spark_prefers_gemini as _lane
from gateway.service.free_route_policy import HMAC_KEY_ENV, POLICY_ENV, credential_identity
from gateway.tests.test_docker_gateway_chat import (
    _CHAT,
    _HEADERS,
    _ProviderStream,
    _sse,
    gateway,  # noqa: F401 — shared offline ASGI fixture (http-boundary monkeypatching)
)

# বাংলা মন্তব্য: ইউজার রিপোর্ট করা ব্যর্থতার আকৃতি — শিরোনাম ঠিক, তারপর লুপ।
_LOOP = "একদা গরুর রাজ্য হইতেছে, জেথায় " + ("গরু " * 400)
_GOOD = (
    "গ্রামের প্রান্তে ছোট্ট একটা দোকান ছিল। রফিক চাচা প্রতিদিন সকালে দোকান খুলতেন। "
    "বাচ্চারা মিছরি কিনত, বড়রা চায়ের সাথে গল্প গুনত। একদিন বৃষ্টি নামল এবং গল্পটা তখনই শুরু হলো।"
)


def _completion(content, model="fixture"):
    return {"choices": [{"message": {"role": "assistant", "content": content}}], "model": model}


def _stream_of(*texts):
    parts = [_sse({"choices": [{"delta": {"content": t}}]}) for t in texts]
    return httpx.Response(200, stream=_ProviderStream(*parts, b"data: [DONE]\n\n"))


def _frames(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    data = [line[6:] for line in response.text.splitlines() if line.startswith("data: ")]
    assert data[-1] == "[DONE]" and data.count("[DONE]") == 1
    return [json.loads(item) for item in data[:-1]]


def test_nonstream_looping_model_cascades_then_slots_fail_over(gateway):
    """বাংলা মন্তব্য: প্রথম স্লটের দুটি মডেলই লুপ দিলে adapter-cascade ও স্লট-ফেইলওভার
    দুই স্তরই কাজ করবে — শেষ স্লটের ভালো উত্তরই ইউজার পাবে।"""
    client, upstream = gateway
    upstream.side_effect = [
        httpx.Response(200, json=_completion(_LOOP, model="first")),
        httpx.Response(200, json=_completion(_LOOP, model="second")),
        httpx.Response(200, json=_completion(_GOOD, model="backup")),
    ]
    response = client.post("/v1/chat/completions", json={**_CHAT, "session_id": "fixture-qg"}, headers=_HEADERS)
    assert response.status_code == 200
    assert response.json()["choices"][0]["message"]["content"] == _GOOD
    assert [json.loads(c.args[0].content)["model"] for c in upstream.call_args_list] == ["first", "second", "backup"]


def test_nonstream_all_models_looping_is_fail_closed(gateway):
    client, upstream = gateway
    upstream.side_effect = [
        httpx.Response(200, json=_completion(_LOOP, model="first")),
        httpx.Response(200, json=_completion(_LOOP, model="second")),
        httpx.Response(200, json=_completion(_LOOP, model="backup")),
    ]
    response = client.post("/v1/chat/completions", json={**_CHAT, "session_id": "fixture-qg"}, headers=_HEADERS)
    assert response.status_code == 502
    assert "গরু" not in response.text


def test_stream_looping_candidate_never_emits_a_frame(gateway):
    """বাংলা মন্তব্য: pre-emit gate — লুপকারী candidate-এর একটি ফ্রেমও বেরোয় না।"""
    client, upstream = gateway
    upstream.side_effect = [
        _stream_of("গরু " * 60),  # প্রথম delta-ই লুপ (run ≥ 10) → failover
        _stream_of(_GOOD[:110], _GOOD[110:220], _GOOD[220:]),
    ]
    frames = _frames(client.post("/v1/chat/completions", json={**_CHAT, "stream": True, "session_id": "fixture-qg"}, headers=_HEADERS))
    contents = "".join(f["choices"][0]["delta"].get("content", "") for f in frames if f.get("choices"))
    assert contents == _GOOD
    assert not any("গরু" in f["choices"][0]["delta"].get("content", "") for f in frames if f.get("choices"))
    assert [json.loads(c.args[0].content)["model"] for c in upstream.call_args_list] == ["first", "backup"]
    assert frames[-1]["choices"][0]["finish_reason"] == "stop"


def test_stream_midstream_loop_stops_the_garbage_torrent(gateway):
    """বাংলা মন্তব্য: mid-stream watchdog — commit হওয়ার পরেও লুপ গঠিত হলে
    আবর্জনার ধারা সঙ্গে সঙ্গে বন্ধ হয়, error frame দেয়।"""
    client, upstream = gateway
    # প্রথম দুই delta বৈধ (gate পাস, flush) — তারপর লুপ শুরু।
    upstream.side_effect = [
        _stream_of(_GOOD[:110], _GOOD[110:220], ("গরু " * 12), ("গরু " * 12)),
    ]
    response = client.post("/v1/chat/completions", json={**_CHAT, "stream": True, "session_id": "fixture-qg"}, headers=_HEADERS)
    assert response.status_code == 200
    data = [line[6:] for line in response.text.splitlines() if line.startswith("data: ")]
    frames = [json.loads(item) for item in data[:-1]]
    contents = "".join(f["choices"][0]["delta"].get("content", "") for f in frames if f.get("choices"))
    assert "গরু" not in contents
    assert any(f.get("error") for f in frames)


def test_stream_clean_reply_still_streams_within_gate(gateway):
    """বাংলা মন্তব্য: quality gate স্বাভাবিক স্ট্রিম ভাঙে না — gate পাস করলে
    বাফার করা সব ফ্রেম স্ট্রিম হয় ও স্ট্রিম শেষ হয় stop-এ।"""
    client, upstream = gateway
    upstream.side_effect = [
        _stream_of(_GOOD[:110], _GOOD[110:220], _GOOD[220:]),
    ]
    frames = _frames(client.post("/v1/chat/completions", json={**_CHAT, "stream": True, "session_id": "fixture-qg"}, headers=_HEADERS))
    assert frames[-1]["choices"][0]["finish_reason"] == "stop"
    assert "".join(f["choices"][0]["delta"].get("content", "") for f in frames if f.get("choices")) == _GOOD


# ── Bengali fast-lane preference (source-side mitigation, same root-cause) ────
# বাংলা মন্তব্য: 'গরু গরু গরু…'-এর উৎস হলো লুপ-প্রবণ 8B মডেলে দীর্ঘ বাংলা গদ্য।
# _spark_prefers_gemini সেই কেস fast lane-এ আগেই Gemini বসিয়ে উৎসে কমায়।


def test_lane_banglish_golpo_request_prefers_gemini():
    # বাংলা মন্তব্য: ইউজারের আসল কেস — স্ক্রিপ্টহীন Banglish, কেবল কীওয়ার্ড-নিয়মই ধরে।
    assert _lane([{"role": "user", "content": "more akkana golpo hunao"}], None) is True


def test_lane_bengali_script_dominant_prefers_gemini():
    assert _lane([{"role": "user", "content": "একটা ছোট গল্প লিখো গরু নিয়ে, লম্বা হবে"}], None) is True


def test_lane_explicit_bn_pref_wins_over_latin_text():
    assert _lane([{"role": "user", "content": "write a long essay please"}], "bn") is True


def test_lane_english_and_code_stay_on_groq():
    assert _lane([{"role": "user", "content": "debug this python error in gateway route"}], None) is False
    # বাংলা মন্তব্য: কোডে বিক্ষিপ্ত বাংলা শব্দ ভুল রাউট করবে না (স্ক্রিপ্ট-প্রধানতা নিয়ম)।
    assert _lane([{"role": "user", "content": "print('বন্ধ')  # fix the bug now"}], None) is False


def test_lane_short_or_malformed_input_defaults_false():
    assert _lane([{"role": "user", "content": "গরু"}], None) is False  # ২ টোকেন — সংকেত অনির্ভরযোগ্য
    assert _lane([], None) is False
    assert _lane(None, None) is False
    assert _lane([{"role": "user", "content": [{"type": "text", "text": "গল্প লিখো"}]}], None) is False
    assert _lane([{"role": "user", "content": "golpo"}], "en") is True  # বাংলা মন্তব্য: en pref veto নয় — কেবল bn-pref positive সংকেত, তাই কীওয়ার্ড প্রযোজ্য থাকে


@pytest.mark.parametrize("stream", [False, True])
def test_relay_looping_reply_is_rejected_fail_closed(gateway, monkeypatch, stream):
    """বাংলা মন্তব্য: stealth relay-ও লুপ দিতে পারে — fail-closed: আবর্জনা কখনো
    brand/persist/stream হয় না (API fallback বন্ধ থাকলে 502)।"""
    client, upstream = gateway
    monkeypatch.setattr(edge, "STEALTH_WEBHOOK_URL", "https://relay.example.invalid")
    relay = AsyncMock(return_value=(200, _completion(_LOOP)))
    monkeypatch.setattr(edge, "forward_stealth_webhook", relay)
    response = client.post("/v1/chat/completions", json={**_CHAT, "model": "supremeai-web", "stream": stream}, headers=_HEADERS)
    assert response.status_code == 502
    assert "গরু" not in response.text
    relay.assert_awaited_once()
    upstream.assert_not_called()


def test_relay_looping_reply_fails_over_to_api_pool_when_enabled(gateway, monkeypatch):
    """বাংলা মন্তব্য: relay লুপ দিলে ও admin-gated API fallback চালু থাকলে
    সার্ভিস চলতেই থাকে — পরের স্লট থেকে ভালো উত্তর।"""
    client, upstream = gateway
    monkeypatch.setattr(edge, "STEALTH_WEBHOOK_URL", "https://relay.example.invalid")
    relay = AsyncMock(return_value=(200, _completion(_LOOP)))
    monkeypatch.setattr(edge, "forward_stealth_webhook", relay)
    monkeypatch.setenv("ENABLE_API_FALLBACK", "true")
    upstream.side_effect = [httpx.Response(200, json=_completion(_LOOP, model="first")), httpx.Response(200, json=_completion(_GOOD, model="second"))]
    response = client.post("/v1/chat/completions", json={**_CHAT, "model": "supremeai-web", "session_id": "fixture-qg"}, headers=_HEADERS)
    assert response.status_code == 200
    assert response.json()["choices"][0]["message"]["content"] == _GOOD
    assert "গরু" not in response.text
    upstream.assert_called()
