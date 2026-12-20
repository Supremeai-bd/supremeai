"""Regression test: stream failure before first token falls back to non-stream completion."""

from unittest.mock import AsyncMock

from gateway.tests.test_docker_gateway_chat import _CHAT, _HEADERS, _stream_frames, edge, gateway  # noqa: F401


def test_stream_failure_before_first_token_recovers_via_nonstream_fallback(gateway, monkeypatch):  # noqa: F811
    client, _ = gateway

    async def failing_stream(*_args, **_kwargs):
        yield "error", {"status": 503, "error": "upstream stream hiccup"}

    monkeypatch.setattr(edge, "stream_chat_completion_events", failing_stream)
    monkeypatch.setattr(
        edge,
        "forward_chat_completion",
        AsyncMock(return_value=(200, {"choices": [{"message": {"content": "Recovered via non-stream"}}]})),
    )

    response = client.post("/v1/chat/completions", json={**_CHAT, "stream": True}, headers=_HEADERS)
    assert response.status_code == 200
    frames = _stream_frames(response)
    assert all("error" not in f for f in frames)
    contents = "".join(f["choices"][0]["delta"].get("content", "") for f in frames if f.get("choices"))
    assert "Recovered via non-stream" in contents
