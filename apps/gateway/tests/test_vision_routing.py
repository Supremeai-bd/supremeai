"""Tests for multimodal vision routing isolation and fallback safety.

Ensures that requests containing image attachments are strictly routed to
multimodal-capable providers (Gemini / OpenAI) and never silently fall back
to text-only models (Groq / OpenRouter / Mistral), which would refuse images
with hallucinations like "I don't have the ability to view or interpret images".
"""

from unittest.mock import MagicMock

from gateway.service.route_arbiter import DynamicRouteArbiter, KeySlot


def test_choose_best_route_with_image_excludes_text_only_providers():
    """Vision requests must never fall back to text-only providers (Groq, Mistral, etc.)."""
    squad = MagicMock()

    # Setup slots for both gemini and groq
    gemini_slot = KeySlot(
        name="gemini-main",
        key="sk-gemini-test",
        provider="gemini",
        ewma_latency_ms=200.0,
    )

    groq_slot = KeySlot(
        name="groq-fast",
        key="sk-groq-test",
        provider="groq",
        ewma_latency_ms=50.0,
    )

    def mock_get_candidate_slots(provider="auto", *, vision=False):
        if provider == "gemini":
            return [("gemini", gemini_slot)]
        if provider == "groq":
            return [("groq", groq_slot)]
        if provider == "auto":
            return [("groq", groq_slot), ("gemini", gemini_slot)]
        return []

    squad.get_candidate_slots.side_effect = mock_get_candidate_slots

    arbiter = DynamicRouteArbiter(squad=squad)

    # 1. Without image: Groq is allowed and preferred for low latency
    decision_text = arbiter.choose_best_route(
        requested_model="auto",
        preferred_provider=None,
        adaptive_routes={},
        stealth_available=False,
        has_image=False,
    )
    providers_text = [p for p, _ in decision_text.candidate_slots]
    assert "groq" in providers_text

    # 2. With image: Groq MUST be excluded; only vision providers allowed
    decision_vision = arbiter.choose_best_route(
        requested_model="gemini-flash-lite-latest",
        preferred_provider="gemini",
        adaptive_routes={},
        stealth_available=False,
        has_image=True,
    )
    providers_vision = [p for p, _ in decision_vision.candidate_slots]
    assert "groq" not in providers_vision
    assert all(p in ("gemini", "openai") for p in providers_vision)


# ── Plan 0.3: vision text fallback (OCR text when all vision lanes fail) ────

import base64 as _b64


def test_extract_image_fallback_text_from_client_ocr():
    from gateway.service.chat_completion.fallback_errors import (
        extract_image_fallback_text,
    )

    body = {
        "messages": [
            {
                "role": "user",
                "content": "এই নথিতে মোট কত টাকা?",
                "attachments": [
                    {"name": "bill.png", "mimeType": "image/png", "extractedText": "মোট: ৳১,২৫০"}
                ],
            }
        ]
    }
    text = extract_image_fallback_text(body, None)
    assert "৳১,২৫০" in text


def test_extract_image_fallback_text_inline_ocr_block():
    from gateway.service.chat_completion.fallback_errors import (
        extract_image_fallback_text,
    )

    body = {
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "সারসংক্ষেপ করো [OCR: রাজস্ব ৪২% বৃদ্ধি পেয়েছে]"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                ],
            }
        ]
    }
    text = extract_image_fallback_text(body, None)
    assert "রাজস্ব ৪২% বৃদ্ধি" in text


def test_extract_image_fallback_text_empty_without_ocr():
    """No OCR anywhere and no text layer in the image bytes -> honest empty
    (caller then returns the previous honest 502, never a fabricated answer)."""
    from gateway.service.chat_completion.fallback_errors import (
        extract_image_fallback_text,
    )

    png = _b64.b64encode(b"\x89PNG\r\n\x1a\nnot-a-real-png").decode()
    body = {
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "কী আছে ছবিতে?"},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png}"}},
                ],
            }
        ]
    }
    assert extract_image_fallback_text(body, None) == ""


def test_build_vision_text_fallback_body_strips_images_and_notes_text():
    from gateway.service.chat_completion.fallback_errors import (
        build_vision_text_fallback_body,
    )

    body = {
        "model": "supreme-spark",
        "messages": [
            {"role": "system", "content": "You are helpful."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "মোট কত?"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                ],
            },
        ],
    }
    new_body = build_vision_text_fallback_body(body, "মোট: ৳১,২৫০")
    # Original untouched, image part gone from the new body, OCR text noted.
    assert body["messages"][1]["content"][1]["type"] == "image_url"
    joined = str(new_body["messages"])
    assert "image_url" not in joined
    assert "মোট: ৳১,২৫০" in joined
    assert "মোট কত?" in joined


from gateway.tests.test_docker_gateway_chat import gateway  # noqa: F401


def test_vision_failure_recovers_via_text_fallback(gateway, monkeypatch):  # noqa: F811
    """Plan 0.3 acceptance: vision keys unavailable -> the question about an
    image document is still answered in text mode from client OCR, branded
    degraded instead of a 502."""
    from unittest.mock import AsyncMock

    from gateway.tests.test_docker_gateway_chat import _HEADERS, edge

    captured = {}

    async def failing_forward(provider, key, payload, **_kw):
        captured.setdefault("calls", []).append((provider, payload))
        # First (vision) calls fail; the text-fallback body succeeds.
        msgs = payload.get("messages") or []
        joined = str(msgs)
        if "image_url" in joined or "data:image" in joined:
            return 503, {"error": "vision lane down"}
        return 200, {"choices": [{"message": {"content": "মোট বিল ৳১,২৫০ (OCR থেকে)"}}]}

    monkeypatch.setattr(edge, "forward_chat_completion", AsyncMock(side_effect=failing_forward))

    png_b64 = _b64.b64encode(b"\x89PNG\r\n\x1a\nx").decode()
    payload = {
        "model": "supreme-spark",
        "messages": [
            {
                "role": "user",
                "content": "এই নথিতে মোট কত টাকা?",
                "attachments": [
                    {
                        "name": "bill.png",
                        "mimeType": "image/png",
                        "data": png_b64,
                        "extractedText": "মোট: ৳১,২৫০",
                    }
                ],
            }
        ],
    }
    response = gateway[0].post("/v1/chat/completions", json=payload, headers=_HEADERS)
    assert response.status_code == 200, response.text[:400]
    data = response.json()
    assert "৳১,২৫০" in str(data)
    assert data.get("supremeai", {}).get("degraded") == "vision-text-fallback"
