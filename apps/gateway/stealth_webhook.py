"""SupremeAI stealth web-relay forwarder (Priority-1 $0 engine).

Mirrors the contract in docs/SUPREMEAI_BROWSER_INTEGRATION.md §9.6:
  POST <STEALTH_WEBHOOK_URL>/api/chat   (or configured path — always rewritten
                                        to the OpenAI-compatible
                                        /v1/chat/completions target)
  headers: X-Stealth-Secret (when configured)
  body:    the OpenAI chat-completion request body (messages, model, ...)
  returns: (status, parsed_json_or_none, latency_ms)

Transport (2026-12-21 speed audit):
- Primary: the shared pooled httpx.AsyncClient (keep-alive + HTTP/2 + TLS
  session reuse) — the old transport opened a fresh TCP+TLS handshake and sent
  ``Connection: close`` per request, paying full handshake RTT every call.
  httpx is already a hard gateway dependency (provider_chain / adapters), so
  this adds no new package.
- Fallback: the original stdlib asyncio transport, kept verbatim for
  dependency-light/offline environments (and as the honest fallback if the
  pooled client cannot be constructed).
- Negative-result cache (``service.relay_health``): a relay that just answered
  404/5xx or timed out is fast-skipped with (0, None, 0) during its cooldown
  instead of paying the full RTT again. Admin purge: POST /admin/relay/refresh.

The function is injectable into create_app so tests can stub it deterministically.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import ssl
import time
from collections.abc import Awaitable, Callable
from typing import Any

ForwardFn = Callable[[str, str | None, bytes, float], Awaitable[tuple[int, Any, int]]]


def assemble_sse_completion(text: str) -> dict[str, Any] | None:
    """Assemble an SSE stream (`data: {...}`) into a standard chat.completion dict."""
    if not text or "data:" not in text:
        return None
    chunks: list[str] = []
    meta: dict[str, Any] = {}
    for raw_line in text.splitlines():
        line_s = raw_line.strip()
        if not line_s.startswith("data:"):
            continue
        payload_s = line_s[5:].strip()
        if not payload_s or payload_s == "[DONE]":
            continue
        try:
            chunk = json.loads(payload_s)
        except json.JSONDecodeError:
            continue
        if not meta and isinstance(chunk, dict):
            meta = chunk
        for ch in (chunk.get("choices") or []) if isinstance(chunk, dict) else []:
            delta = ch.get("delta") or ch.get("message") or {}
            if isinstance(delta, dict) and delta.get("content"):
                chunks.append(str(delta["content"]))
    if not chunks:
        return None
    parsed: dict[str, Any] = {
        "id": meta.get("id", "chatcmpl-stealth-relay"),
        "object": "chat.completion",
        "created": meta.get("created", 0),
        "model": meta.get("model", "supremeai-fast"),
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "".join(chunks)},
                "finish_reason": "stop",
            }
        ],
    }
    if "supremeai" in meta:
        parsed["supremeai"] = meta["supremeai"]
    return parsed


def _normalize_target(url: str) -> str:
    """Rewrite the operator URL to the exact /v1/chat/completions target.

    বাংলা: operators STEALTH_WEBHOOK_URL-এ base host, /api/chat বা /chat
    লিখতে পারেন — ব্রিজ বোঝে শুধু OpenAI-compatible path। (adapters.
    normalize_stealth_url-এর হালকা প্রতিরূপ; এই মডিউল dependency-light থাকুক।)
    """
    full = url if "://" in url else "http://" + url
    base = full.split("?", 1)[0].rstrip("/")
    if base.endswith(("/api/chat", "/chat", "/dispatch", "/mcp")):
        base = base.rsplit("/", 1)[0].rstrip("/")
    if not base.endswith("/v1/chat/completions"):
        if base.endswith("/v1"):
            base = base + "/chat/completions"
        else:
            base = base + "/v1/chat/completions"
    return base + (full[len(full.split("?", 1)[0]):] if "?" in full else "")


async def _forward_pooled(
    target: str,
    secret: str | None,
    body: bytes,
    timeout: float,
) -> tuple[int, Any, int] | None:
    """Pooled-httpx transport; None means "unavailable, use the stdlib path"."""
    try:
        import httpx

        try:
            from gateway.service.relay_health import (
                is_relay_down,
                note_relay_failure,
                note_relay_success,
            )
        except ImportError:  # flat namespace (gateway/ on sys.path)
            from service.relay_health import (  # type: ignore[no-redef]
                is_relay_down,
                note_relay_failure,
                note_relay_success,
            )

        # বাংলা: সাম্প্রতে 404/5xx/timeout দেখা রিলে — শূন্য RTT-তে সৎ
        # transport failure (কলার তখন সরাসরি পরের উৎসে fail over করে)।
        if is_relay_down(target):
            return 0, None, 0

        started = time.monotonic()
        # বাংলা: adapters-এর shared stealth client পুনঃব্যবহার — এক পুল, এক
        # জীবনচক্র; import ফাংশনের ভিতরে (module-load cycle এড়াতে)।
        try:
            from gateway.service.providers.adapters import _get_stealth_client
        except ImportError:
            from service.providers.adapters import _get_stealth_client  # type: ignore[no-redef]
        client = _get_stealth_client()
        headers = {"Content-Type": "application/json"}
        if secret:
            headers["X-Stealth-Secret"] = secret
            headers["Authorization"] = f"Bearer {secret}"
        try:
            resp = await client.post(
                target,
                content=body,
                headers=headers,
                timeout=httpx.Timeout(timeout, connect=5.0),
            )
        except (httpx.HTTPError, OSError, asyncio.TimeoutError):
            note_relay_failure(target, 0, "connect")
            return 0, None, int((time.monotonic() - started) * 1000)
        status = resp.status_code
        parsed: Any = None
        if resp.content:
            try:
                parsed = json.loads(resp.content)
            except (json.JSONDecodeError, UnicodeDecodeError):
                try:
                    parsed = assemble_sse_completion(resp.content.decode("utf-8", errors="replace"))
                except Exception:
                    parsed = None
        if 200 <= status < 300:
            note_relay_success(target)
        else:
            note_relay_failure(target, status, f"http_{status}")
        return status, parsed, int((time.monotonic() - started) * 1000)
    except Exception:
        # বাংলা: pooled পথে অপ্রত্যাশিত সমস্যা হলে stdlib পথই চুক্তি বহন করবে।
        return None


async def _forward_stdlib(
    url: str,
    secret: str | None,
    body: bytes,
    timeout: float = 10.0,
) -> tuple[int, Any, int]:
    """Original stdlib asyncio transport (verbatim behaviour, no pooling)."""
    if not url:
        return 0, None, 0
    started = time.monotonic()
    full = _normalize_target(url)
    rest = full.split("://", 1)[1]
    host_port, _, path = rest.partition("/")
    host, _, port_s = host_port.partition(":")
    secure = full.startswith("https")
    port = int(port_s) if port_s else (443 if secure else 80)
    path = "/" + path if path else "/"

    try:
        if secure:
            opener = asyncio.open_connection(
                host, port, ssl=ssl.create_default_context()
            )
        else:
            opener = asyncio.open_connection(host, port)
        reader, writer = await asyncio.wait_for(opener, timeout=timeout)
    except (OSError, asyncio.TimeoutError, ssl.SSLError):
        return 0, None, int((time.monotonic() - started) * 1000)

    try:
        headers = (
            f"POST {path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n"
        )
        if secret:
            headers += f"X-Stealth-Secret: {secret}\r\n"
        headers += "\r\n"
        writer.write(headers.encode("latin-1") + body)
        await writer.drain()

        status_line = (
            await asyncio.wait_for(reader.readline(), timeout=timeout)
        ).decode("latin-1")
        parts = status_line.split(" ")
        status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        resp_headers: dict[str, str] = {}
        while True:
            line = (await asyncio.wait_for(reader.readline(), timeout=timeout)).decode(
                "latin-1"
            )
            if line in ("\r\n", "\n", ""):
                break
            k, _, v = line.partition(":")
            resp_headers[k.strip().lower()] = v.strip()
        resp_body = b""
        if "content-length" in resp_headers:
            resp_body = await asyncio.wait_for(
                reader.readexactly(int(resp_headers["content-length"])), timeout=timeout
            )
        else:
            try:
                resp_body = await asyncio.wait_for(reader.read(), timeout=timeout)
            except asyncio.TimeoutError:
                pass
        parsed = None
        if resp_body:
            try:
                parsed = json.loads(resp_body)
            except (json.JSONDecodeError, UnicodeDecodeError):
                try:
                    parsed = assemble_sse_completion(resp_body.decode("utf-8", errors="replace"))
                except Exception:
                    parsed = None
        return status, parsed, int((time.monotonic() - started) * 1000)
    except (OSError, asyncio.TimeoutError, ssl.SSLError, ValueError):
        return 0, None, int((time.monotonic() - started) * 1000)
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


async def forward_stealth_webhook(
    url: str,
    secret: str | None,
    body: bytes,
    timeout: float = 10.0,
) -> tuple[int, Any, int]:
    """Forward a chat-completion request to the stealth (browser) relay.

    Returns (http_status, parsed_json_or_None, latency_ms). On transport
    failure returns (0, None, latency_ms) so callers can fail over honestly
    without fabricating a response.
    """
    if not url:
        return 0, None, 0
    target = _normalize_target(url)
    pooled = await _forward_pooled(target, secret, body, timeout)
    if pooled is not None:
        return pooled
    return await _forward_stdlib(url, secret, body, timeout)
