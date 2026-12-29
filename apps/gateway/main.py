"""SupremeAI Gateway — unified provider gateway (issue #336).

FastAPI/Starlette implementation of api-schemas/gateway.openapi.yaml:

- ``GET /health`` + ``GET /healthz`` — credential-free probes (OpenAPI security: [])
- ``GET /v1/models`` — enabled models from the routing policy (scope ``models``)
- ``POST /v1/chat/completions`` — OpenAI-compatible completions (scope ``chat``);
  ``stream: true`` relays Server-Sent Events with ``event:``/``data:`` framing
  (docs/MCP_CONNECT.md §3) and the ``data: [DONE]`` terminal sentinel
- Sliding-window rate limiting → standardized JSON error contract on
  429/503 with ``X-RateLimit-*`` + ``Retry-After`` headers (AC2)
- Provider failover via gateway/provider_chain.py — exhaustion → 502 with a
  REDACTED transition ledger (zero silent fallback, provider names visible,
  keys NEVER — OpenAPI §ChatCompletionResponse model description)

Wire honesty: usage is echoed only when the provider reported it; ``model``
names the endpoint that ACTUALLY served the request.

App factory (``create_app``) keeps every dependency injectable — the pytest
suite drives it fully offline via fastapi.testclient.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from .config import ConfigError, GatewayConfig
from .provider_chain import (
    _FORWARDED_KEYS as FORWARDED_KEYS,
)
from .provider_chain import (
    AttemptFn,
    AttemptResult,
    Endpoint,
    ProviderChainExhausted,
    _default_attempt,
    execute_chain,
)
from .rate_limit import SlidingWindowLimiter

try:
    from .sanitization import (
        SECRET_MASK,
        redact_secrets_in_text,
        sanitize,
        sanitize_error_message,
    )
except (ImportError, ModuleNotFoundError):  # pragma: no cover - script-mode fallback
    from sanitization import (  # type: ignore
        sanitize,
        sanitize_error_message,
    )

GATEWAY_VERSION = "1.0.0"
logger = logging.getLogger("supremeai.gateway")
SUPREME_COMMIT_SHA = __import__("os").getenv("SUPREME_COMMIT_SHA", "unknown")
SUPREME_BUILD_TIME = __import__("os").getenv("SUPREME_BUILD_TIME", "unknown")
SUPREME_VERSION = GATEWAY_VERSION

# বাংলা মন্তব্য (audit 2026-12-28 wildcard elimination): the sanitization
# names used in this module (SECRET_MASK, redact_secrets_in_text, sanitize,
# sanitize_error_message) are imported explicitly above; the former wildcard
# re-export blocks that followed were dead weight and are removed.

# --- request bounding (bandwidth + memory protection) ----------------------
# Before this guard the chat route read `await request.json()` with no ceiling:
# a single client could POST a 500 MB body and the gateway would buffer it all
# in RAM (the process is capped at 512 MB on the free Render plan, so the
# failure mode is an OOM kill of the public API, not a 413). Render also bills
# bandwidth per byte, so an unbounded body is simultaneously a cost bug.
DEFAULT_MAX_REQUEST_BYTES = 1024 * 1024
# A chat request with >200 messages is either an attack or a client bug; the
# provider APIs reject it anyway, so reject it here first (cheaper and it keeps
# the failover chain from spending 8 upstream calls learning the same thing).
DEFAULT_MAX_MESSAGES = 200


def _limit(name: str, default: int) -> int:
    """Read a positive int env knob per request (no import-time freeze)."""
    try:
        value = int(__import__("os").getenv(name, str(default)))
    except ValueError:
        return default
    return value if value > 0 else default


async def _read_limited_body(request: Request, limit: int) -> tuple[bytes | None, JSONResponse | None]:
    """Read the request body, refusing anything larger than `limit`.

    Content-Length is honoured as a fast reject; chunked bodies (no header) are
    read incrementally and abandoned the moment they cross the limit, so the
    oversized payload never lands in memory in full.
    """
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > limit:
                return None, _too_large(limit)
        except ValueError:
            return None, error_response(
                400,
                err_type="invalid_request_error",
                code="invalid_content_length",
                message="Content-Length header is not a valid integer.",
            )
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            return None, _too_large(limit)
        chunks.append(chunk)
    return b"".join(chunks), None


def _too_large(limit: int) -> JSONResponse:
    return error_response(
        413,
        err_type="invalid_request_error",
        code="request_too_large",
        message=f"Request body exceeds the {limit}-byte limit.",
    )


# --- standardized JSON error contract (AC2) --------------------------------


def error_response(
    status: int,
    *,
    err_type: str,
    code: str,
    message: str,
    param: str | None = None,
    headers: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    payload: dict[str, Any] = {
        "error": {
            "message": sanitize_error_message(message),
            "type": err_type,
            "param": param,
            "code": code,
        }
    }
    if extra:
        payload.update(sanitize(extra))
    return JSONResponse(status_code=status, content=payload, headers=headers or {})


def _redact_ledger(ledger: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep provider/model/outcome/status; drop anything key-shaped."""
    safe = {"index", "provider", "model", "outcome", "status", "latency_ms", "detail"}
    out = []
    for entry in ledger:
        item = {k: v for k, v in entry.items() if k in safe}
        if "detail" in item and isinstance(item["detail"], str):
            item["detail"] = sanitize_error_message(item["detail"])
        out.append(item)
    return out


# --- auth -------------------------------------------------------------------


def authenticate(request: Request, config: GatewayConfig) -> JSONResponse | None:
    """X-SupremeAI-Key -> 401/403, or guest mode (chat scope) when missing."""
    key = request.headers.get("x-supremeai-key")
    if not key:
        from .config import ApiKeyRecord

        request.state.key_record = ApiKeyRecord(
            owner="guest", scopes=frozenset({"chat"})
        )
        return None
    record = config.api_keys.get(key)
    if record is None:
        return error_response(
            401,
            err_type="authentication_error",
            code="invalid_api_key",
            message="Unknown SUPREMEAI_API_KEY - credential invalid or revoked.",
        )
    request.state.key_record = record
    return None


def require_scope(request: Request, scope: str) -> JSONResponse | None:
    record = getattr(request.state, "key_record", None)
    if record is None or scope not in record.scopes:
        return error_response(
            403,
            err_type="permission_error",
            code="insufficient_scope",
            message=f"Key lacks required scope '{scope}'.",
        )
    return None


# --- rate limiting (AC2) ----------------------------------------------------


def rate_limit_headers(
    response: Response, limiter: SlidingWindowLimiter, decision
) -> None:
    response.headers["X-RateLimit-Limit"] = str(limiter.max_requests)
    response.headers["X-RateLimit-Remaining"] = str(decision.remaining)
    response.headers["X-RateLimit-Reset"] = str(decision.reset_epoch)


def _client_ip(request: Request) -> str:
    """Trusted-proxy-aware client IP for bucketing.

    The platform proxy (Render) appends the real client IP as the LAST
    X-Forwarded-For hop; client-supplied leftmost values are spoofable and
    must not be trusted for bucketing (same doctrine as
    gateway/service/app.py::_client_ip). Trusting the leftmost hop would
    let an unauthenticated caller mint a fresh rate-limit budget per
    request by rotating a fake X-Forwarded-For header.
    """
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        last_hop = xff.split(",")[-1].strip()
        if last_hop:
            return last_hop
    return request.client.host if request.client else "anonymous"


def build_key_limiters(config: GatewayConfig) -> dict[str, Any]:
    """One limiter per owner that declared its own budget in the policy.

    Owners without a `rate_limit` override share the global limiter (unchanged
    behaviour). This is what makes a multi-key setup actually useful: six
    clients each get six *independent* budgets, so one noisy client cannot
    429 the other five — before this, `rate_limit` was global and every
    authenticated caller drained the same window.

    বাংলা (২০২৬-১২-২৯ audit Cat4 P1): আগে per-owner limiter সবসময় in-process
    ছিল — blue/green দুই replica-তে একই owner দুটো আলাদা budget পেত
    (কার্যকর সীমা দ্বিগুণ)। এখন ``REDIS_URL``/``SUPREMEAI_REDIS_URL`` থাকলে
    per-owner limiter-ও Redis-backed (owner-ভেদে আলাদা prefix সহ), ঠিক
    global limiter-এর মতোই; Redis বানাতে ব্যর্থ হলে in-process fallback।
    """
    import os

    redis_url = os.environ.get("REDIS_URL") or os.environ.get("SUPREMEAI_REDIS_URL")
    limiters: dict[str, Any] = {}
    for record in config.api_keys.values():
        if record.max_requests is None and record.window_seconds is None:
            continue
        window_s = record.window_seconds or config.rate_limit_window_s
        max_requests = record.max_requests or config.rate_limit_max_requests
        limiter: Any = None
        if redis_url:
            try:
                from .rate_limit import RedisSlidingWindowLimiter

                limiter = RedisSlidingWindowLimiter(
                    window_s,
                    max_requests,
                    redis_url=redis_url,
                    prefix=f"supremeai:rl:owner:{record.owner}:",
                )
            except Exception as exc:  # noqa: BLE001 - in-process fallback
                logger.warning(
                    "gateway: per-owner Redis limiter বানানো যায়নি (%s) — in-process fallback",
                    exc,
                )
                limiter = None
        limiters[record.owner] = limiter or SlidingWindowLimiter(
            window_s=window_s,
            max_requests=max_requests,
        )
    return limiters


async def check_rate_limit(
    request: Request,
    limiter: SlidingWindowLimiter,
    key_limiters: dict[str, SlidingWindowLimiter] | None = None,
):
    """Per-identity sliding window (proxy-aware client IP fallback).

    Bucketing MUST use :func:`_client_ip`, never ``request.client.host``:
    behind Render/Fastly the socket peer is the platform proxy, so every
    anonymous caller would share one global bucket (one client could 429 the
    whole fleet).

    Authenticated traffic is bucketed by the key's non-secret **owner label**
    (``request.state.key_record``, already resolved by ``authenticate``), so no
    credential — raw or hashed — ever becomes a limiter key in process memory
    or in a Redis key name. Keys sharing an owner share that owner's budget,
    which is the intended per-tenant semantics.
    """
    record = getattr(request.state, "key_record", None)
    owner = getattr(record, "owner", None)
    if owner and owner != "guest":
        key_id = f"owner:{owner}"
        if key_limiters and owner in key_limiters:
            return await key_limiters[owner].check(key_id)
    else:
        key_id = "ip:" + _client_ip(request)
    return await limiter.check(key_id)


def build_429(limiter: SlidingWindowLimiter, decision) -> JSONResponse:
    """Standardized JSON error contract for a rejected request (AC2)."""
    return error_response(
        429,
        err_type="rate_limit_error",
        code="rate_limit_exceeded",
        message=(
            f"Rate limit exceeded: {limiter.max_requests} requests per "
            f"{limiter.window_s}s window. Honor Retry-After; never hot-loop."
        ),
        headers={
            "Retry-After": str(decision.retry_after_s or 1),
            "X-RateLimit-Limit": str(limiter.max_requests),
            "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": str(decision.reset_epoch),
        },
    )


# --- SSE framing (AC1) ------------------------------------------------------

SSE_CHUNK_EVENT = "chat.completion.chunk"
SSE_ERROR_EVENT = "error"
SSE_DONE_EVENT = "done"


def sse_frame(event: str, data: str) -> str:
    """One SSE frame per docs/MCP_CONNECT.md §3 (event:/data: lines, blank-line terminator)."""
    return f"event: {event}\ndata: {data}\n\n"


def openai_chunk(
    completion_id: str,
    created: int,
    model: str,
    delta: dict[str, Any] | None,
    finish_reason: str | None,
) -> str:
    return json.dumps(
        {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [
                {"index": 0, "delta": delta or {}, "finish_reason": finish_reason}
            ],
        }
    )


async def relay_stream(
    chain,
    payload: bytes,
    completion_id: str,
    stream_fn,
) -> AsyncIterator[str]:
    """Relay provider deltas as SSE; fail over ONLY before the first chunk.

    Once chunks flow, a provider failure becomes an honest ``event: error``
    frame (restarting mid-stream would duplicate output — silent-fabrication
    is banned). Terminal frames are ``event: done`` + ``data: [DONE]``.
    """
    created = int(time.time())
    served_by: str | None = None
    upstream: Any = None
    try:
        for endpoint in chain:
            opened = False
            if upstream is not None:
                # previous endpoint produced no client-visible output → release
                # its provider iterator before moving down the chain
                with contextlib.suppress(Exception):
                    await upstream.aclose()
                upstream = None
            try:
                upstream = stream_fn(endpoint, payload).__aiter__()
                async for event in upstream:
                    if event["type"] == "chunk":
                        if not opened:
                            opened = True
                            served_by = f"{endpoint.provider}/{endpoint.model}"
                        yield sse_frame(
                            SSE_CHUNK_EVENT,
                            openai_chunk(
                                completion_id,
                                created,
                                served_by,
                                event.get("delta"),
                                event.get("finish_reason"),
                            ),
                        )
                    elif event["type"] == "error":
                        if not opened:
                            # pre-first-chunk provider failure → failover, no wire noise
                            break
                        yield sse_frame(
                            SSE_ERROR_EVENT,
                            json.dumps(
                                {
                                    "error": {
                                        "message": sanitize_error_message(
                                            event.get(
                                                "message", "provider stream failed"
                                            )
                                        ),
                                        "type": "api_error",
                                        "param": None,
                                        "code": "provider_stream_error",
                                        "served_by": served_by,
                                    }
                                }
                            ),
                        )
                        return
                if opened:
                    # clean provider EOF → terminal
                    yield sse_frame(SSE_DONE_EVENT, "[DONE]")
                    return
                continue  # provider failed before any chunk → next endpoint
            except (
                OSError,
                RuntimeError,
                ValueError,
                TimeoutError,
                ConnectionError,
                json.JSONDecodeError,
                UnicodeDecodeError,
            ) as exc:
                if not opened:
                    continue  # pre-first-chunk failure → failover to next endpoint
                yield sse_frame(
                    SSE_ERROR_EVENT,
                    json.dumps(
                        {
                            "error": {
                                "message": sanitize_error_message(
                                    f"provider stream interrupted: {exc}"
                                )[:300],
                                "type": "api_error",
                                "param": None,
                                "code": "provider_stream_interrupted",
                                "served_by": served_by,
                            }
                        }
                    ),
                )
                return
        # exhausted before any chunk
        yield sse_frame(
            SSE_ERROR_EVENT,
            json.dumps(
                {
                    "error": {
                        "message": "all providers in the chain failed before streaming began",
                        "type": "api_error",
                        "param": None,
                        "code": "chain_exhausted",
                    }
                }
            ),
        )
        yield sse_frame(SSE_DONE_EVENT, "[DONE]")
    except asyncio.CancelledError:
        # Client disconnected — unwind through finally, then propagate
        raise
    finally:
        # Always release the upstream provider iterator (normal EOF, mid-stream
        # error, client disconnect/cancellation) so no provider stream leaks.
        if upstream is not None:
            with contextlib.suppress(Exception):
                await upstream.aclose()


def parse_completion_response(result: AttemptResult) -> dict[str, Any]:
    """Parse a provider completion body honestly (no fabricated usage)."""
    try:
        body = json.loads(result.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError("provider returned a non-JSON completion body") from None
    if not isinstance(body, dict):
        raise TypeError("provider returned a non-object completion body")
    choices = body.get("choices") or []
    if not choices:
        raise ValueError("provider completion body has no choices")
    return body


# --- app factory ------------------------------------------------------------


def _resolve_gateway_collaborators(config, limiter, attempt_fn, stream_fn, stealth_webhook_fn, memory_store, capability_router, circuit_breaker):
    """Injectable collaborator defaults (extracted from create_app)."""
    if circuit_breaker is None:
        from .circuit_breaker import CircuitBreaker

        circuit_breaker = CircuitBreaker()

    # Credentials-aware filtering outcome (config.parse_routing_policy):
    # make boot-time chain surgery visible in logs — never key material.
    if config.skipped_endpoints:
        logger.info(
            "gateway: %d uncredentialed endpoint(s) skipped at boot: %s",
            len(config.skipped_endpoints),
            ", ".join(f"{ep.provider}/{ep.model}" for ep in config.skipped_endpoints),
        )
    if config.uncredentialed_chains:
        logger.warning(
            "gateway: chain(s) with NO credentialed provider kept intact: %s",
            ", ".join(config.uncredentialed_chains),
        )

    if limiter is None:
        import os

        redis_url = os.environ.get("REDIS_URL") or os.environ.get("SUPREMEAI_REDIS_URL")
        if redis_url:
            try:
                from .rate_limit import RedisSlidingWindowLimiter

                limiter = RedisSlidingWindowLimiter(
                    config.rate_limit_window_s,
                    config.rate_limit_max_requests,
                    redis_url=redis_url,
                )
            except Exception:  # noqa: BLE001 - fallback to in-memory sliding window limiter on redis failure
                from .rate_limit import SlidingWindowLimiter

                limiter = SlidingWindowLimiter(
                    config.rate_limit_window_s, config.rate_limit_max_requests
                )
        else:
            from .rate_limit import SlidingWindowLimiter

            limiter = SlidingWindowLimiter(
                config.rate_limit_window_s, config.rate_limit_max_requests
            )

    # P0: guest (anonymous) per-IP daily request budget. Caps free-tier abuse so
    # an unauthenticated caller cannot drain the key pool. Tunable via
    # SUPREMEAI_GUEST_DAILY_MAX (default 40/day/IP; set 0 to disable).
    import os as _os_mod

    guest_daily_limiter: Any = None
    try:
        guest_daily_max = int(_os_mod.environ.get("SUPREMEAI_GUEST_DAILY_MAX", "40"))
    except (TypeError, ValueError):
        guest_daily_max = 40
    if guest_daily_max > 0:
        _redis_url = _os_mod.environ.get("REDIS_URL") or _os_mod.environ.get(
            "SUPREMEAI_REDIS_URL"
        )
        if _redis_url:
            try:
                from .rate_limit import RedisSlidingWindowLimiter

                guest_daily_limiter = RedisSlidingWindowLimiter(
                    86400,
                    guest_daily_max,
                    redis_url=_redis_url,
                    prefix="supremeai:guestdaily:",
                )
            except Exception:  # noqa: BLE001 - fall back to in-memory limiter
                from .rate_limit import SlidingWindowLimiter

                guest_daily_limiter = SlidingWindowLimiter(86400, guest_daily_max)
        else:
            from .rate_limit import SlidingWindowLimiter

            guest_daily_limiter = SlidingWindowLimiter(86400, guest_daily_max)

    if memory_store is None:
        import os as _os

        qdrant_url = _os.environ.get("QDRANT_URL") or _os.environ.get(
            "SUPREMEAI_QDRANT_URL"
        )
        if qdrant_url:
            try:
                from .memory import QdrantMemoryStore

                memory_store = QdrantMemoryStore(
                    qdrant_url=qdrant_url,
                    api_key=_os.environ.get("QDRANT_API_KEY"),
                )
            except (ImportError, ModuleNotFoundError, OSError, RuntimeError):
                from .memory import MemoryStore

                memory_store = MemoryStore()
        else:
            from .memory import MemoryStore

            memory_store = MemoryStore()
    if stealth_webhook_fn is None:
        from .stealth_webhook import forward_stealth_webhook as _fwd

        async def stealth_webhook_fn(url, secret, body, timeout=10.0):
            return await _fwd(url, secret, body, timeout)

    return circuit_breaker, os, limiter, guest_daily_limiter, _os, memory_store, stealth_webhook_fn


def _build_gateway_app(circuit_breaker):
    """FastAPI app + CORS + base middleware (extracted from create_app)."""
    app = FastAPI(
        title="SupremeAI API",
        version=GATEWAY_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,  # docs lockdown completion: /openapi.json served the full 70-path route inventory (incl. admin route names) to unauthenticated callers.
    )

    # Observability seam: operator reads of provider health do not need the
    # private closure.
    app.state.circuit_breaker = circuit_breaker

    import os as _cors_os

    _cors_origins = [
        "https://supremeai-studio.pages.dev",
        "https://supremeai-studio.paykaribazaronline.workers.dev",
        "http://localhost:3000",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
    ]
    _studio_url = _cors_os.environ.get("STUDIO_FRONTEND_URL", "").strip()
    if _studio_url and _studio_url not in _cors_origins:
        _cors_origins.append(_studio_url)
    _extra = _cors_os.environ.get("SUPREMEAI_CORS_ORIGINS", "")
    if _extra:
        _cors_origins.extend(o.strip() for o in _extra.split(",") if o.strip())

    from fastapi.middleware.cors import CORSMiddleware

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        # Security hardening (audit 2026-11-11): wildcard subdomains of
        # open-registration hosting platforms (pages.dev / vercel.app /
        # workers.dev) must not receive credentialed cross-origin responses.
        # Enumerate exact production origins in _cors_origins instead.
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$",
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "Origin",
            "Referer",
            "X-Requested-With",
            "X-SupremeAI-Key",
            "x-supremeai-key",
            "X-Device-Fingerprint",
            "X-CSRF-Token",
            "X-Request-ID",
            "X-Correlation-ID",
            "X-JIT-OTP",
            "Idempotency-Key",
            "Cache-Control",
            "apikey",
            "X-API-Key",
        ],
        expose_headers=[
            "Content-Length",
            "X-Pagination-Total",
            "X-Request-ID",
            "X-Correlation-ID",
        ],
    )
    # বাংলা মন্তব্য: #1036 ফিক্স — অনুমোদিত অরিজিন ছাড়া credentials হেডার অপসারণ
    from gateway.service.cors_guard import GatewayStrictCorsMiddleware
    app.add_middleware(GatewayStrictCorsMiddleware)

    return app


async def _chat_completions_impl(request, config, gate, guest_daily_limiter, capability_router, stream_fn, attempt_fn, circuit_breaker, attach_rate_headers):
    """chat_completions body (extracted from create_app nested endpoint)."""
    if (err := authenticate(request, config)) is not None:
        return err
    if (err := await gate(request, "chat")) is not None:
        return err

    # P0: enforce a per-IP daily budget for anonymous (guest) callers so an
    # unauthenticated client cannot drain the key pool before signing up.
    key_record = getattr(request.state, "key_record", None)
    is_guest = key_record is None or getattr(key_record, "owner", "") == "guest"
    if is_guest and guest_daily_limiter is not None:
        guest_ip = _client_ip(request)
        guest_decision = await guest_daily_limiter.check(guest_ip)
        if not guest_decision.allowed:
            return error_response(
                429,
                err_type="rate_limit_error",
                code="guest_daily_limit",
                message=(
                    "Guest daily free-tier limit reached. Create a free account "
                    "to keep chatting with a higher daily allowance."
                ),
                headers={
                    "Retry-After": str(guest_decision.retry_after_s or 3600),
                    "X-RateLimit-Limit": str(guest_daily_limiter.max_requests),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(guest_decision.reset_epoch),
                },
            )

    raw_body, too_large = await _read_limited_body(
        request, _limit("GATEWAY_MAX_REQUEST_BYTES", DEFAULT_MAX_REQUEST_BYTES)
    )
    if too_large is not None:
        return too_large
    try:
        body = json.loads(raw_body or b"")
    except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="malformed_json",
            message="Request body is not valid JSON.",
        )
    messages = body.get("messages") if isinstance(body, dict) else None
    if not isinstance(messages, list) or not messages:
        return error_response(
            400,
            err_type="invalid_request_error",
            code="missing_messages",
            message="'messages' must be a non-empty array (OpenAPI ChatCompletionRequest).",
        )
    max_messages = _limit("GATEWAY_MAX_MESSAGES", DEFAULT_MAX_MESSAGES)
    if len(messages) > max_messages:
        return error_response(
            400,
            err_type="invalid_request_error",
            code="too_many_messages",
            message=f"'messages' exceeds the {max_messages}-entry limit.",
        )
    model = body.get("model", "auto")
    wants_stream = bool(body.get("stream", False))

    # Capability routing: model="capability:<name>" (or a registered
    # capability name used directly) resolves through the injected
    # CapabilityRouter instead of a static chain. Falls back to the
    # configured chain_for resolution otherwise (fail-closed).
    resolved_chain = None
    resolved_alias = None
    resolved_cap = None
    if isinstance(model, str) and capability_router is not None:
        cap_name = model.removeprefix("capability:")
        caps = getattr(capability_router, "capabilities", list)()
        if cap_name and (model.startswith("capability:") or cap_name in caps):
            selection = capability_router.select(cap_name)
            if selection.account is not None:
                from .config import Endpoint

                resolved_chain = (
                    Endpoint(
                        provider=selection.account.provider,
                        model=selection.account.model,
                    ),
                )
                resolved_alias = selection.account.alias
                resolved_cap = cap_name
    if resolved_chain is None:
        try:
            chain = config.chain_for(model if isinstance(model, str) else "auto")
        except (ConfigError, KeyError, ValueError):
            return error_response(
                400,
                err_type="invalid_request_error",
                code="unknown_model",
                message=f"No routing chain configured for model '{model}'.",
            )
    else:
        chain = resolved_chain

    # Forward OpenAI-compatible knobs (temperature, max_tokens, tools,
    # response_format, ...). Dropping them silently made the gateway ignore
    # tool calling and every sampling parameter, so agents could not act.
    forwarded = {
        key: body[key] for key in FORWARDED_KEYS if body.get(key) is not None
    }
    payload = json.dumps(
        {"messages": messages, "stream": wants_stream, **forwarded}
    ).encode()
    request.state.capability_alias = resolved_alias
    request.state.capability_name = resolved_cap
    completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"

    if wants_stream:
        if stream_fn is None:
            # Default stdlib transport relays the non-stream completion as
            # a single chunk — honest, no fabricated deltas.
            async def default_stream(endpoint, pl):
                res = await (attempt_fn or _default_attempt)(endpoint, pl)
                if res.status >= 400:
                    yield {
                        "type": "error",
                        "status": res.status,
                        "message": f"provider HTTP {res.status}",
                    }
                    return
                try:
                    parsed = parse_completion_response(res)
                except ValueError:
                    # বাংলা (CWE-209/CodeQL stack-trace): exception-এর বার্তা
                    # কখনো response-এ যায় না — লগে থাকে, ক্লায়েন্ট স্থির বার্তা পায়।
                    yield {
                        "type": "error",
                        "status": res.status,
                        "message": "provider returned a malformed response",
                    }
                    return
                content = (parsed["choices"][0].get("message") or {}).get(
                    "content", ""
                )
                yield {
                    "type": "chunk",
                    "delta": {"role": "assistant", "content": content},
                    "finish_reason": None,
                }
                yield {"type": "chunk", "delta": {}, "finish_reason": "stop"}

            relay = default_stream
        else:
            relay = stream_fn
        return StreamingResponse(
            relay_stream(chain, payload, completion_id, relay),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    result = await execute_chain(
        chain, payload, attempt_fn=attempt_fn, circuit_breaker=circuit_breaker
    )
    cap_name = getattr(request.state, "capability_name", None)
    alias = getattr(request.state, "capability_alias", None)
    if cap_name is not None and alias is not None and capability_router is not None:
        status = getattr(result, "status", 200)
        if status < 400:
            capability_router.record_success(
                cap_name,
                alias,
                latency_ms=getattr(result, "latency_ms", 0.0) or 0.0,
            )
        else:
            capability_router.record_failure(cap_name, alias)
    served_model = f"{result.endpoint.provider}/{result.endpoint.model}"
    try:
        parsed = parse_completion_response(result)
    except ValueError:
        return error_response(
            502,
            err_type="api_error",
            code="provider_malformed_response",
            message="provider returned a malformed response",
        )
    usage = parsed.get("usage")  # honesty: echo ONLY if provider reported it
    out: dict[str, Any] = {
        "id": completion_id,
        "object": "chat.completion",
        "created": int(time.time()),
        "model": served_model,
        "choices": parsed["choices"],
    }
    if usage is not None:
        out["usage"] = usage
    # F2 experience writer (#2527): fire-and-forget turn-outcome record.
    # Default OFF (BRAIN_EXPERIENCE_ENABLED unset → strict no-op: zero
    # network, zero latency); never blocks or breaks the response path.
    from .service.brain_adapter import schedule_experience_record

    # Tenant = the authenticated key owner; guests never write learning data.
    schedule_experience_record(
        messages,
        wants_stream,
        out,
        tenant_id=None if is_guest else getattr(key_record, "owner", None),
    )
    # F4 verification label (#2539): honest evidence-gated status on
    # task-like answers — local only, never implies fulfillment.
    from .service.brain_adapter import attach_verification_label

    attach_verification_label(messages, wants_stream, out)
    return attach_rate_headers(request, JSONResponse(out))

async def _create_embeddings_impl(request, config, gate, attach_rate_headers):
    """create_embeddings body (extracted from create_app nested endpoint)."""
    if (err := authenticate(request, config)) is not None:
        return err
    if (err := await gate(request, "chat")) is not None:
        return err
    raw_body, too_large = await _read_limited_body(request, _limit("GATEWAY_MAX_REQUEST_BYTES", DEFAULT_MAX_REQUEST_BYTES))
    if too_large is not None:
        return too_large
    try:
        body = json.loads(raw_body or b"")
    except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="malformed_json",
            message="Request body is not valid JSON.",
        )
    if not isinstance(body, dict):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_body",
            message="Request body must be a JSON object.",
        )
    from .service.embeddings import (
        EmbeddingProviderError,
        embed_texts,
    )
    from .service.embeddings import (
        build_response as build_embeddings_response,
    )

    encoding_format = body.get("encoding_format") or "float"
    try:
        outcome = await embed_texts(
            body.get("input"), body.get("model"), encoding_format=encoding_format
        )
    except ValueError:
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_embeddings_input",
            message="invalid embeddings input (input must be a non-empty string or array of strings)",
        )
    except EmbeddingProviderError:
        # semantic provider ব্যর্থ = সৎ 502 — silent fallback নেই (স্পেস-মিক্সিং রোধ)।
        return error_response(
            502,
            err_type="api_error",
            code="embedding_provider_error",
            message="embedding provider error (upstream failure — see server logs)",
        )
    return attach_rate_headers(
        request,
        JSONResponse(build_embeddings_response(outcome, encoding_format)),
    )

async def _create_moderation_impl(request, config, gate, attach_rate_headers):
    """create_moderation body (extracted from create_app nested endpoint)."""
    if (err := authenticate(request, config)) is not None:
        return err
    if (err := await gate(request, "chat")) is not None:
        return err
    raw_body, too_large = await _read_limited_body(request, _limit("GATEWAY_MAX_REQUEST_BYTES", DEFAULT_MAX_REQUEST_BYTES))
    if too_large is not None:
        return too_large
    try:
        body = json.loads(raw_body or b"")
    except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="malformed_json",
            message="Request body is not valid JSON.",
        )
    if not isinstance(body, dict):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_body",
            message="Request body must be a JSON object.",
        )
    from .service.moderation import (
        build_response as build_moderation_response,
    )
    from .service.moderation import (
        moderate_inputs,
    )

    try:
        results = moderate_inputs(body.get("input"))
    except ValueError:
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_moderation_input",
            message="invalid moderation input (input must be a non-empty string or array of strings)",
        )
    return attach_rate_headers(
        request, JSONResponse(build_moderation_response(results))
    )

async def _create_image_generation_impl(request, config, gate, attach_rate_headers):
    """create_image_generation body (extracted from create_app nested endpoint)."""
    if (err := authenticate(request, config)) is not None:
        return err
    if (err := await gate(request, "chat")) is not None:
        return err
    raw_body, too_large = await _read_limited_body(request, _limit("GATEWAY_MAX_REQUEST_BYTES", DEFAULT_MAX_REQUEST_BYTES))
    if too_large is not None:
        return too_large
    try:
        body = json.loads(raw_body or b"")
    except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="malformed_json",
            message="Request body is not valid JSON.",
        )
    if not isinstance(body, dict):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_body",
            message="Request body must be a JSON object.",
        )
    from .service.image_generation import (
        ImageGenerationUnavailable,
        generate_images,
    )
    from .service.image_generation import (
        build_response as build_image_response,
    )

    try:
        images = await generate_images(
            body.get("prompt"), body.get("model"), body.get("n")
        )
    except ValueError:
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_image_request",
            message="invalid image generation request",
        )
    except ImageGenerationUnavailable:
        return error_response(
            503,
            err_type="api_error",
            code="image_generation_unavailable",
            message="image generation is currently unavailable (see server logs)",
        )
    return attach_rate_headers(
        request,
        JSONResponse(build_image_response(images, created=int(time.time()))),
    )

async def _multi_model_consensus_impl(request, config, gate, attach_rate_headers, attempt_fn, stealth_webhook_fn):
    """multi_model_consensus body (extracted from create_app nested endpoint)."""
    if (err := authenticate(request, config)) is not None:
        return err
    if (err := await gate(request, "chat")) is not None:
        return err
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="malformed_json",
            message="Request body is not valid JSON.",
        )
    if not isinstance(body, dict):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_body",
            message="Request body must be a JSON object.",
        )

    import os as _os

    stealth_url = _os.environ.get("STEALTH_WEBHOOK_URL", "")
    stealth_secret = _os.environ.get("STEALTH_WEBHOOK_SECRET")
    stealth_timeout = float(_os.environ.get("STEALTH_WEBHOOK_TIMEOUT", "10"))
    payload = json.dumps(body).encode()

    async def run_provider_slot(provider_name: str):
        try:
            chain = config.chain_for("auto")
        except (ConfigError, KeyError, ValueError) as exc:
            return {"provider": provider_name, "status": 503, "error": sanitize_error_message(exc)}
        endpoint = None
        for ep in chain:
            if ep.provider == provider_name:
                endpoint = ep
                break
        if endpoint is None:
            return {
                "provider": provider_name,
                "status": 503,
                "error": "no endpoint configured for provider",
            }
        try:
            res = await (attempt_fn or _default_attempt)(endpoint, payload)
        except (
            OSError,
            RuntimeError,
            ValueError,
            TimeoutError,
            ConnectionError,
        ) as exc:
            logger.warning("probe failed for %s (%s)", provider_name, type(exc).__name__)
            return {"provider": provider_name, "status": 0, "error": "probe failed (see server logs)"}
        parsed = None
        try:
            parsed = json.loads(res.body) if res.body else None
        except (json.JSONDecodeError, ValueError, TypeError):
            parsed = None
        return {
            "provider": provider_name,
            "slot": f"{endpoint.provider}/{endpoint.model}",
            "status": res.status,
            "response": parsed,
        }

    tasks = []
    if stealth_url:

        async def _stealth():
            status, parsed, latency = await stealth_webhook_fn(
                stealth_url, stealth_secret, payload, stealth_timeout
            )
            return {
                "provider": "stealth-web",
                "status": status,
                "latency_ms": latency,
                "response": parsed,
            }

        tasks.append(_stealth())
    tasks.append(run_provider_slot("groq"))
    tasks.append(run_provider_slot("gemini"))

    import asyncio as _asyncio

    results = await _asyncio.gather(*tasks, return_exceptions=True)
    safe = []
    for r in results:
        if isinstance(r, Exception):
            safe.append({"provider": "unknown", "status": 0, "error": sanitize_error_message(str(r))[:200]})
        else:
            safe.append(r)
    return attach_rate_headers(
        request,
        JSONResponse(
            {
                "status": "success",
                "timestamp": int(time.time()),
                "consensus_count": len(
                    [
                        r
                        for r in safe
                        if isinstance(r, dict)
                        and (st := r.get("status")) is not None
                        and isinstance(st, int)
                        and 200 <= st < 300
                    ]
                ),
                "responses": safe,
            }
        ),
    )

async def _memory_store_endpoint_impl(request, config, limit_request, memory_store, attach_rate_headers):
    """memory_store_endpoint body (extracted from create_app nested endpoint)."""
    if (err := authenticate(request, config)) is not None:
        return err
    active, decision = await limit_request(request)
    if not decision.allowed:
        return build_429(active, decision)
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="malformed_json",
            message="Request body is not valid JSON.",
        )
    if not isinstance(body, dict):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_body",
            message="Request body must be a JSON object.",
        )
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        return error_response(
            400,
            err_type="invalid_request_error",
            code="missing_text",
            message="'text' must be a non-empty string.",
        )
    if len(text) > 10000:
        return error_response(
            400,
            err_type="invalid_request_error",
            code="text_too_large",
            message="'text' must be at most 10000 characters.",
        )
    namespace = body.get("namespace", "default")
    if not isinstance(namespace, str):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_namespace",
            message="'namespace' must be a string.",
        )
    if not namespace or len(namespace) > 64:
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_namespace",
            message="'namespace' must be 1..64 characters.",
        )
    item_id = body.get("id")
    if item_id is not None and not isinstance(item_id, str):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_id",
            message="'id' must be a string.",
        )
    metadata = body.get("metadata", {})
    if not isinstance(metadata, dict):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_metadata",
            message="'metadata' must be an object.",
        )
    item = memory_store.store(
        text=text, namespace=namespace, item_id=item_id, metadata=metadata
    )
    persisted = True
    degraded = False
    if hasattr(memory_store, "degraded"):
        degraded = bool(memory_store.degraded)
        persisted = not degraded
    return attach_rate_headers(
        request,
        JSONResponse(
            {
                "status": "stored",
                "id": item.id,
                "namespace": item.namespace,
                "created": item.created,
                "persisted": persisted,
                "degraded": degraded,
            }
        ),
    )

async def _memory_search_endpoint_impl(request, config, limit_request, memory_store, attach_rate_headers):
    """memory_search_endpoint body (extracted from create_app nested endpoint)."""
    if (err := authenticate(request, config)) is not None:
        return err
    active, decision = await limit_request(request)
    if not decision.allowed:
        return build_429(active, decision)
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="malformed_json",
            message="Request body is not valid JSON.",
        )
    if not isinstance(body, dict):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_body",
            message="Request body must be a JSON object.",
        )
    query = body.get("query")
    if not isinstance(query, str) or not query.strip():
        return error_response(
            400,
            err_type="invalid_request_error",
            code="missing_query",
            message="'query' must be a non-empty string.",
        )
    top_k = body.get("top_k", 5)
    if (
        not isinstance(top_k, int)
        or isinstance(top_k, bool)
        or top_k < 1
        or top_k > 256
    ):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_top_k",
            message="'top_k' must be an integer in [1,256].",
        )
    namespace = body.get("namespace")
    if namespace is not None and not isinstance(namespace, str):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_namespace",
            message="'namespace' must be a string.",
        )
    threshold = body.get("score_threshold", 0.0)
    if not isinstance(threshold, (int, float)) or isinstance(threshold, bool):
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_threshold",
            message="'score_threshold' must be a number.",
        )
    hits = memory_store.search(
        query=query, top_k=top_k, namespace=namespace, threshold=float(threshold)
    )
    return attach_rate_headers(
        request,
        JSONResponse(
            {
                "status": "ok",
                "count": len(hits),
                "hits": hits,
            }
        ),
    )

async def _memory_search_get_impl(request, config, limit_request, memory_store, attach_rate_headers):
    """memory_search_get body (extracted from create_app nested endpoint)."""
    if (err := authenticate(request, config)) is not None:
        return err
    active, decision = await limit_request(request)
    if not decision.allowed:
        return build_429(active, decision)
    query = request.query_params.get("q") or request.query_params.get("query")
    if not query:
        return error_response(
            400,
            err_type="invalid_request_error",
            code="missing_query",
            message="query param 'q' or 'query' required.",
        )
    try:
        top_k = int(request.query_params.get("top_k", "5"))
    except ValueError:
        return error_response(
            400,
            err_type="invalid_request_error",
            code="invalid_top_k",
            message="'top_k' must be an integer.",
        )
    namespace = request.query_params.get("namespace")
    hits = memory_store.search(query=query, top_k=top_k, namespace=namespace)
    return attach_rate_headers(
        request, JSONResponse({"status": "ok", "count": len(hits), "hits": hits})
    )


def create_app(
    config: GatewayConfig,
    *,
    limiter: SlidingWindowLimiter | None = None,
    attempt_fn: AttemptFn | None = None,
    stream_fn=None,
    stealth_webhook_fn=None,
    memory_store=None,
    capability_router=None,
    circuit_breaker: Any = None,
) -> FastAPI:
    """Build the gateway. Every collaborator is injectable for offline tests."""
    # Provider-health breaker: built per app so two apps in one process (tests,
    # or a gateway + an admin app) never share cooldown state. One that is never
    # consulted is worse than none, so it is wired into execute_chain below.
    circuit_breaker, os, limiter, guest_daily_limiter, _os, memory_store, stealth_webhook_fn = _resolve_gateway_collaborators(config, limiter=limiter, attempt_fn=attempt_fn, stream_fn=stream_fn, stealth_webhook_fn=stealth_webhook_fn, memory_store=memory_store, capability_router=capability_router, circuit_breaker=circuit_breaker)
    app = _build_gateway_app(circuit_breaker)

    @app.middleware("http")
    async def supreme_build_metadata(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Supreme-Commit-Sha"] = __import__("os").getenv(
            "SUPREME_COMMIT_SHA", "unknown"
        )
        response.headers["X-Supreme-Build-Time"] = __import__("os").getenv(
            "SUPREME_BUILD_TIME", "unknown"
        )
        response.headers["X-Supreme-Version"] = GATEWAY_VERSION
        return response

    # ---- Native Admin Auth Endpoints (Zero-Firebase) ----
    try:
        from .admin_auth import router as admin_auth_router
    except (ImportError, ModuleNotFoundError):
        from admin_auth import router as admin_auth_router
    app.include_router(admin_auth_router)

    # ---- Frontend compatibility endpoints (admin dashboard full coverage) ----
    # B2 (#2074): `gateway/frontend_compat.py` was a star-import shim of this very
    # module — import the canonical module directly (identical router object).
    try:
        from .service.frontend_compat import router as fe_compat_router
    except (ImportError, ModuleNotFoundError):
        from service.frontend_compat import router as fe_compat_router
    app.include_router(fe_compat_router)

    # ---- health (no auth, OpenAPI security: []) ----
    @app.get("/health")
    @app.get("/healthz")
    @app.get("/health/live")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "supremeai-api",
            "version": GATEWAY_VERSION,
            "chains": sorted(config.chains),
            "modules": {
                "gateway": "healthy",
                "command": "healthy",
                "agents": "healthy",
                "skills": "healthy",
                "mcp": "healthy",
            },
        }

    @app.get("/health/ready")
    async def health_ready() -> Response:
        degraded = False
        if memory_store is not None and hasattr(memory_store, "degraded"):
            try:
                degraded = bool(memory_store.degraded)
            except Exception:  # noqa: BLE001 - readiness must not raise
                degraded = True
        if degraded or not config.chains:
            return JSONResponse(
                status_code=503,
                content={
                    "status": "not_ready",
                    "service": "supremeai-api",
                    "version": GATEWAY_VERSION,
                    "degraded": degraded,
                },
            )
        return JSONResponse(
            status_code=200,
            content={
                "status": "ready",
                "service": "supremeai-api",
                "version": GATEWAY_VERSION,
                "degraded": False,
            },
        )

    # ---- Prometheus metrics exporter (#1934) ----
    try:
        from .metrics_exporter import record_request, render_metrics
    except (ImportError, ModuleNotFoundError):
        from metrics_exporter import record_request, render_metrics

    @app.middleware("http")
    async def _metrics_recorder(request: Request, call_next):
        start = time.time()
        response = await call_next(request)
        try:
            record_request(request.method, request.url.path, response.status_code, time.time() - start)
        except Exception as exc:  # noqa: BLE001
            import logging
            logging.getLogger(__name__).debug("Gateway metric recording failed (%s)", type(exc).__name__)
        return response

    @app.get("/metrics")
    async def _prometheus_metrics(request: Request) -> Response:
        import os
        expected = (os.getenv("METRICS_SCRAPE_TOKEN") or "").strip()
        if expected:
            # Header-only token: URL query credentials leak into access logs.
            supplied = (request.headers.get("x-metrics-token") or "").strip()
            if supplied != expected:
                return Response(status_code=403, content="forbidden")
        body, ctype = render_metrics()
        return Response(content=body, media_type=ctype)
    @app.get("/command/health")
    async def command_health() -> dict[str, Any]:
        import os
        return {
            "status": "ok",
            "service": "command",
            "telegram_configured": bool(os.environ.get("TELEGRAM_BOT_TOKEN")),
        }

    @app.get("/agents/health")
    async def agents_health() -> dict[str, Any]:
        return {"status": "ok", "service": "agents", "version": "1.0.0"}

    @app.get("/skills/health")
    async def skills_health() -> dict[str, Any]:
        return {"status": "ok", "service": "skills", "marketplace": "online"}

    @app.get("/mcp/health")
    async def mcp_health() -> dict[str, Any]:
        try:
            from .mcp import mcp_control_plane
            count = len(mcp_control_plane.list_tools())
        except Exception:  # noqa: BLE001 - graceful degradation if mcp control plane is uninitialized
            count = 0
        return {"status": "ok", "service": "mcp", "tools_count": count}

    @app.get("/mcp/tools")
    async def mcp_tools() -> dict[str, Any]:
        try:
            from .mcp import mcp_control_plane
            tools = mcp_control_plane.list_tools()
        except Exception:  # noqa: BLE001 - graceful degradation if mcp control plane is uninitialized
            tools = []
        return {"status": "ok", "tools": tools}

    # ---- /v1/models ----
    @app.get("/v1/models")
    async def list_models(request: Request) -> Response:
        if (err := authenticate(request, config)) is not None:
            return err
        if (err := await gate(request, "models")) is not None:
            return err
        seen: dict[str, dict[str, str]] = {}
        for chain in config.chains.values():
            for endpoint in chain:
                seen.setdefault(
                    endpoint.model,
                    {
                        "id": endpoint.model,
                        "object": "model",
                        "owned_by": "supremeai",
                    },
                )
        return attach_rate_headers(
            request,
            JSONResponse(
                {"object": "list", "data": sorted(seen.values(), key=lambda m: m["id"])}
            ),
        )

    def attach_rate_headers(request: Request, response: Response) -> Response:
        """Success responses carry the standardized X-RateLimit-* contract.

        Uses the limiter that actually decided (see `limit_request`), so a key
        with its own budget sees its own limit instead of the global one.
        """
        decision = getattr(request.state, "rate_decision", None)
        if decision is not None:
            rate_limit_headers(
                response, getattr(request.state, "rate_limiter", limiter), decision
            )
        return response

    key_limiters = build_key_limiters(config)

    async def limit_request(request: Request):
        """Apply the right budget (per-owner override or global) once per request.

        Returns the limiter that actually decided, so both the 429 body and the
        success headers report *that* budget instead of the global one.
        """
        record = getattr(request.state, "key_record", None)
        owner = getattr(record, "owner", None)
        active = key_limiters.get(owner, limiter) if owner else limiter
        decision = await check_rate_limit(request, limiter, key_limiters)
        request.state.rate_limiter = active
        request.state.rate_decision = decision  # per-request, no shared-state race
        return active, decision

    async def gate(request: Request, scope: str) -> JSONResponse | None:
        """Shared per-request gate: rate limit first-class, scope pinned."""
        active, decision = await limit_request(request)
        if not decision.allowed:
            return build_429(active, decision)
        return require_scope(request, scope)

    # ---- /v1/chat/completions ----
    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request) -> Response:
        return await _chat_completions_impl(request, config=config, gate=gate, guest_daily_limiter=guest_daily_limiter, capability_router=capability_router, stream_fn=stream_fn, attempt_fn=attempt_fn, circuit_breaker=circuit_breaker, attach_rate_headers=attach_rate_headers)

    # ---- /v1/embeddings : OpenAI-compatible embeddings (local-first) ----
    @app.post("/v1/embeddings")
    async def create_embeddings(request: Request) -> Response:
        return await _create_embeddings_impl(request, config=config, gate=gate, attach_rate_headers=attach_rate_headers)

    # ---- /v1/moderations : OpenAI-compatible moderation (lexical baseline) ----
    @app.post("/v1/moderations")
    async def create_moderation(request: Request) -> Response:
        return await _create_moderation_impl(request, config=config, gate=gate, attach_rate_headers=attach_rate_headers)

    # ---- /v1/images/generations : OpenAI-compatible image generation ----
    @app.post("/v1/images/generations")
    async def create_image_generation(request: Request) -> Response:
        return await _create_image_generation_impl(request, config=config, gate=gate, attach_rate_headers=attach_rate_headers)

    # ---- provider exhaustion → 502 with redacted ledger ----
    # ---- /v1/consensus : parallel Priority-1 (stealth web) + Priority-2 (API squad) ----
    @app.post("/v1/consensus")
    async def multi_model_consensus(request: Request) -> Response:
        return await _multi_model_consensus_impl(request, config=config, gate=gate, attach_rate_headers=attach_rate_headers, attempt_fn=attempt_fn, stealth_webhook_fn=stealth_webhook_fn)

    # ---- /v1/memory/store + /v1/memory/search (P4 sidecar) ----
    @app.post("/v1/memory/store")
    async def memory_store_endpoint(request: Request) -> Response:
        return await _memory_store_endpoint_impl(request, config=config, limit_request=limit_request, memory_store=memory_store, attach_rate_headers=attach_rate_headers)

    @app.post("/v1/memory/search")
    async def memory_search_endpoint(request: Request) -> Response:
        return await _memory_search_endpoint_impl(request, config=config, limit_request=limit_request, memory_store=memory_store, attach_rate_headers=attach_rate_headers)

    @app.get("/v1/memory/search")
    async def memory_search_get(request: Request) -> Response:
        return await _memory_search_get_impl(request, config=config, limit_request=limit_request, memory_store=memory_store, attach_rate_headers=attach_rate_headers)

    @app.exception_handler(ProviderChainExhausted)
    async def chain_exhausted_handler(request: Request, exc: ProviderChainExhausted) -> JSONResponse:
        return error_response(
            502,
            err_type="api_error",
            code="provider_chain_exhausted",
            message="provider chain exhausted",
            extra={"providers_tried": _redact_ledger(exc.ledger)},
        )

    return app


async def _noop_attempt(endpoint: Endpoint, payload: bytes) -> AttemptResult:  # pragma: no cover
    raise RuntimeError("no provider transport configured")
