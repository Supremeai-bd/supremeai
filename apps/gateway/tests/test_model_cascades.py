"""An approved model cascade is bounded to the selected credential and lane."""

import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from gateway.service.free_route_policy import ApprovedRoute
from gateway.service.pool import FederationSquad, KeySlot
from gateway.service.providers import adapters
from gateway.service.route_arbiter import DynamicRouteArbiter


@pytest.fixture(autouse=True)
def _approval(monkeypatch):
    monkeypatch.setattr(adapters, "approved_route", lambda provider, url, _key, **_kw: ApprovedRoute((provider, url, "fixture-tag"), ("first-approved", "second-approved")))
    monkeypatch.setattr(adapters, "_PAID_MODELS", set())


def _mock_http_client(posted):
    @asynccontextmanager
    async def client(_timeout):
        async with httpx.AsyncClient(transport=httpx.MockTransport(posted)) as client:
            yield client

    return client


@pytest.mark.parametrize("status", [400, 402, 404, 429, 503])
@pytest.mark.asyncio
async def test_cascade_only_to_approved_alternate(monkeypatch, status):
    posted = Mock(side_effect=[
        httpx.Response(status),
        httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}),
    ])
    monkeypatch.setattr(adapters, "_pooled_http_client", _mock_http_client(posted))
    status_code, body = await adapters.forward_chat_completion(
        provider="groq", api_key="fixture-key",
        payload={"model": "not-approved", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert status_code == 200 and body["model"] == "second-approved"
    assert [json.loads(call.args[0].content)["model"] for call in posted.call_args_list] == ["first-approved", "second-approved"]


@pytest.mark.asyncio
async def test_model_exhaustion_does_not_reset_unsupported_set(monkeypatch):
    slot = KeySlot("fixture-slot", "fixture-key", "groq", unsupported_models={"first-approved", "second-approved"})
    transport = AsyncMock()
    monkeypatch.setattr(adapters, "_pooled_http_client", transport)
    payload = {"model": "first-approved", "messages": [{"role": "user", "content": "hi"}]}
    status, _ = await adapters.forward_chat_completion("groq", slot.key, payload, slot=slot)
    events = [item async for item in adapters.stream_chat_completion_events("groq", slot.key, payload, slot=slot)]
    assert status == 503 and events[0][0] == "error" and events[0][1]["status"] == 503
    assert slot.unsupported_models == {"first-approved", "second-approved"}
    transport.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "expect_prefix"),
    [
        (
            {"model": "first-approved", "messages": [{"role": "user", "content": "hi"}]},
            "Gemini quota exhausted or rate-limited",
        ),
        (
            {
                "model": "first-approved",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "describe"},
                            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                        ],
                    }
                ],
            },
            "Vision model unavailable: Gemini API quota exhausted",
        ),
    ],
)
async def test_gemini_quota_exhaustion_is_vision_gated_and_cools_the_key(
    monkeypatch, payload, expect_prefix
):
    """#2580 B: text-এ "Vision" লেবেল নয়; 429-এ key quota-cooldown (remaining_free=0)
    এবং error payload-তে status=429 যায়, যাতে caller injury report করতে পারে।"""
    posted = Mock(
        side_effect=[httpx.Response(429), httpx.Response(429)]
    )
    monkeypatch.setattr(adapters, "_pooled_http_client", _mock_http_client(posted))
    slot = KeySlot("fixture-slot", "fixture-key", "gemini", remaining_free=3)
    events = [
        item
        async for item in adapters.stream_chat_completion_events(
            "gemini", slot.key, payload, slot=slot
        )
    ]
    kind, data = events[-1]
    assert kind == "error"
    assert data["error"].startswith(expect_prefix)
    assert data["status"] == 429
    assert slot.remaining_free == 0


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_non_stream_gemini_429_also_cools_the_key(monkeypatch):
    """#1129 B parity: non-stream cascade-এও 429 key-কে quota-cooldown দেয়
    (remaining_free=0) — stream পথের সাথে সামঞ্জস্য (আগে শুধু stream path-এ ছিল)।"""
    posted = Mock(side_effect=[httpx.Response(429), httpx.Response(429)])
    monkeypatch.setattr(adapters, "_pooled_http_client", _mock_http_client(posted))
    slot = KeySlot("fixture-slot", "fixture-key", "gemini", remaining_free=3)
    payload = {"model": "first-approved", "messages": [{"role": "user", "content": "hi"}]}
    status, _ = await adapters.forward_chat_completion("gemini", slot.key, payload, slot=slot)
    assert status == 429
    assert slot.remaining_free == 0


@pytest.mark.asyncio
async def test_cascade_deadline_stops_before_next_model(monkeypatch):
    """Direct adapter callers share a bounded budget, not N×per-model timeout."""
    posted = Mock()
    monkeypatch.setattr(adapters, "_pooled_http_client", _mock_http_client(posted))
    status_code, body = await adapters.forward_chat_completion(
        provider="groq",
        api_key="fixture-key",
        payload={"model": "not-approved", "messages": [{"role": "user", "content": "hi"}]},
        deadline_s=1e-12,
    )
    assert status_code == 504
    assert "deadline exceeded" in body["error"]
    posted.assert_not_called()


def test_cascade_deadline_defaults_to_five_second_budget(monkeypatch):
    monkeypatch.setenv("CHAT_CASCADE_DEADLINE_S", "5.5")
    assert adapters._cascade_deadline_s(None) == 5.5
    assert adapters._cascade_deadline_s(2.0) == 2.0


def test_jules_key_discovery_does_not_confer_approval(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-gemini-a")
    monkeypatch.setenv("JULES_API_KEY", "fixture-gemini-b")
    monkeypatch.setattr(adapters, "approved_route", lambda *_, **_kw: None)
    squad = FederationSquad()
    assert {s.name for s in squad.pools["gemini"].slots} == {"GEMINI_API_KEY", "JULES_API_KEY"}
    assert squad.get_candidate_slots("gemini") == []


def test_route_arbiter_prioritizes_preferred_approved_provider(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "fixture-groq")
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-gemini")
    squad = FederationSquad()
    squad.pools["groq"].slots[0].ewma_latency_ms = 50
    squad.pools["gemini"].slots[0].ewma_latency_ms = 5
    decision = DynamicRouteArbiter(squad=squad).choose_best_route(
        requested_model="supreme-core", preferred_provider="groq", adaptive_routes={}, stealth_available=False,
    )
    assert [provider for provider, _ in decision.candidate_slots] == ["groq", "gemini"]
