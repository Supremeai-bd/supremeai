"""
service/app.py — SupremeAI Unified Provider Gateway (v2.0)

Key Features:
- Concurrent Load-Balanced Dynamic Key Pool (zero hardcoding).
- 6 Providers: Gemini, Groq, OpenRouter, OpenAI, Mistral, Hugging Face.
- Seamless player-substitution failover on 429 / 5xx / 401.
- Stateless cryptographic client key verification via service.keygen (sk-supreme-...).
- Standard OpenAI-compatible /v1/chat/completions and /v1/models surface.
- Unauthenticated live probe: /health and /healthz returning HTTP 200 OK.
- Superadmin / MCP Control Tower administrative inspection & reload endpoints.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import socket
import time
import uuid
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, StrictBool

from .pool import squad
from .attachments import collect_attachments, content_text, inject_image_parts
from .providers.web_engines import RELAY_BASE_URL_ENVS, transport_report
from .providers.adapters import (
    PROVIDER_CONFIGS,
    close_stealth_client,
    forward_chat_completion,
    forward_stealth_webhook,
    has_image_input,
    normalize_stealth_url,
    stream_chat_completion_events,
)
from .telegram_webhook import telegram_router
from .logging_ring import RingBufferLogHandler

# Application module initialization, not OS process creation: a prefork preload
# shares this timestamp with its workers. Elapsed time uses a monotonic clock.
_GATEWAY_STARTED_AT = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
_GATEWAY_STARTED_MONOTONIC = time.monotonic()

try:
    from service.branding import build_brand
except ImportError:  # pragma: no cover - package-relative fallback
    from gateway.service.branding import build_brand

try:
    from service.status_publication import (
        assert_no_operator_fields,
        build_liveness_payload,
        build_public_root_payload,
        build_readiness_payload,
        resolve_version,
    )
except ImportError:  # pragma: no cover - package-relative fallback
    from gateway.service.status_publication import (
        assert_no_operator_fields,
        build_liveness_payload,
        build_public_root_payload,
        build_readiness_payload,
        resolve_version,
    )

try:
    from service.keygen import generate_key, get_signing_secret, verify_key
    from service.providers.web_session import web_bridge
except ImportError:
    try:
        from gateway.service.keygen import generate_key, get_signing_secret, verify_key
    except ImportError:
        def verify_key(key: str) -> dict | None:  # type: ignore[no-redef]
            return None

        def generate_key(client_name: str = "client", quota: str = "standard") -> str:  # type: ignore[no-redef]
            """Fail-closed stub: without keygen nothing can sign a token."""
            raise RuntimeError(
                "keygen unavailable (neither service.keygen nor "
                "gateway.service.keygen is importable): refusing to issue an "
                "unsigned API token"
            )

        def get_signing_secret() -> str:  # type: ignore[no-redef]
            """Fail-closed stub: no signing secret is resolvable without keygen."""
            raise RuntimeError(
                "keygen unavailable (neither service.keygen nor "
                "gateway.service.keygen is importable): no signing secret"
            )
    try:
        from gateway.service.providers.web_session import web_bridge
    except ImportError:
        try:
            from service.providers.web_session import web_bridge
        except ImportError:
            web_bridge = None  # type: ignore[assignment]


try:
    from service.webhook_scout import webhook_scout
except ImportError:
    try:
        from gateway.service.webhook_scout import webhook_scout
    except ImportError:
        webhook_scout = None  # type: ignore[assignment]

try:
    from .storage import (
        add_message,
        create_user,
        delete_conversation,
        get_conversation,
        get_user_by_email,
        get_user_by_id,
        list_conversations,
        save_conversation,
        save_guest_token,
        verify_guest_token,
        verify_user_password,
    )
except ImportError:
    try:
        from gateway.service.storage import (
            add_message,
            create_user,
            delete_conversation,
            get_conversation,
            get_user_by_email,
            get_user_by_id,
            list_conversations,
            save_conversation,
            save_guest_token,
            verify_guest_token,
            verify_user_password,
        )
    except ImportError:
        add_message = None  # type: ignore[assignment]
        create_user = None  # type: ignore[assignment]
        delete_conversation = None  # type: ignore[assignment]
        get_conversation = None  # type: ignore[assignment]
        get_user_by_email = None  # type: ignore[assignment]
        get_user_by_id = None  # type: ignore[assignment]
        list_conversations = None  # type: ignore[assignment]
        save_conversation = None  # type: ignore[assignment]
        save_guest_token = None  # type: ignore[assignment]
        verify_guest_token = None  # type: ignore[assignment]
        verify_user_password = None  # type: ignore[assignment]

# বাংলা মন্তব্য: account preference এক canonical adapter-এ; missing import-এ fake success নয়।
from .preference_store import (
    PreferenceStoreUnavailable, PreferenceValidationError,
    get_user_preferences, save_user_preferences,
)

# ── Provider-Agnostic Context Compiler, Response Guard & Canonical Memory ──
try:
    from .context_compiler import compile_chat_context, resolve_sampling_knobs
    from .web_grounding import fetch_web_context
    from .url_open import fetch_url_context
    from .memory_store import (
        append_canonical_message,
        get_recent_history,
        get_user_durable_memories,
        ingest_consented_personal_memory,
        get_personal_memory_state,
        set_personal_memory_consent,
        clear_personal_memory,
        log_provider_attempt,
    )
    from .response_guard import (
        DEGENERATE_STREAM_TAIL_CHARS,
        is_degenerate_repetition,
        is_stub_content,
        purge_identity_bleed,
        repair_markdown,
        validate_and_sanitize,
    )
except ImportError:
    try:
        from gateway.service.context_compiler import (
            compile_chat_context,
            resolve_sampling_knobs,
        )
        from gateway.service.memory_store import (
            append_canonical_message,
            get_recent_history,
            get_user_durable_memories,
            ingest_consented_personal_memory,
            get_personal_memory_state,
            set_personal_memory_consent,
            clear_personal_memory,
            log_provider_attempt,
        )
        from gateway.service.response_guard import (
            DEGENERATE_STREAM_TAIL_CHARS,
            is_degenerate_repetition,
            is_stub_content,
            purge_identity_bleed,
            repair_markdown,
            validate_and_sanitize,
        )
    except ImportError:
        compile_chat_context = None  # type: ignore[assignment]
        fetch_web_context = None  # type: ignore[assignment]
        fetch_url_context = None  # type: ignore[assignment]
        resolve_sampling_knobs = None  # type: ignore[assignment]
        validate_and_sanitize = None  # type: ignore[assignment]
        purge_identity_bleed = None  # type: ignore[assignment]
        is_stub_content = None  # type: ignore[assignment]
        repair_markdown = None  # type: ignore[assignment]
        is_degenerate_repetition = None  # type: ignore[assignment]
        DEGENERATE_STREAM_TAIL_CHARS = 600  # type: ignore[assignment]
        append_canonical_message = None  # type: ignore[assignment]
        get_recent_history = None  # type: ignore[assignment]
        get_user_durable_memories = None  # type: ignore[assignment]
        ingest_consented_personal_memory = None  # type: ignore[assignment]
        get_personal_memory_state = None  # type: ignore[assignment]
        set_personal_memory_consent = None  # type: ignore[assignment]
        clear_personal_memory = None  # type: ignore[assignment]
        log_provider_attempt = None  # type: ignore[assignment]

try:
    from .request_trace import RequestTrace
except (ImportError, ModuleNotFoundError):  # flat-layout imports (service.app)
    from request_trace import RequestTrace
try:
    from .trivial_input import trivial_reply
except (ImportError, ModuleNotFoundError):  # flat-layout imports (service.app)
    from trivial_input import trivial_reply


# ── Chat-completion engine (Batch 5 extraction) ─────────────────────────────
# বাংলা: _execute_chat_completion ছিল ১,০১৮ লাইনের একটানা কোড — রেপোর সবচেয়ে
# বড় hotspot। ৩৭টি ডেফিনিশন (১,৫৫৬ লাইন) সরিয়ে gateway/service/chat_completion.py
# —তে নেওয়া হয়েছে: stealth-webhook config, route/timeout budget math, বাংলা
# fast-lane, SSE helper, safe-stream-error allowlist, server-side tool loop।
#
# কেন নিরাপদ: ওই closure-এর কোনো সদস্য app.py-র বাকি অংশের কোনো module-level
# নাম ব্যবহার করে না — প্রতিটি free name অন্য মডিউলের import। তাই দুই-মুখী
# নির্ভরতা নেই, আর partial split-এর অবশিষ্টও নেই।
#
# এখানে re-export করা হলো যাতে `gateway.service.app._execute_chat_completion`
# আগের মতোই resolve করে। এটা শুধু সৌন্দর্য নয় — বাধ্যতামূলক:
#   * test_capability_relay.py      app_module._execute_chat_completion patch করে
#   * test_chat_tool_loop.py        _tool_loop_upstream / _run_server_tool_loop patch করে
# এই নামগুলো app-এর namespace-এ না থাকলে ওই টেস্টগুলো নীরে ব্যর্থ হতো।
from .chat_completion import (  # noqa: E402
    STEALTH_WEBHOOK_URL,
    STEALTH_WEBHOOK_SECRET,
    STEALTH_WEBHOOK_TIMEOUT,
    CHAT_ROUTE_DEADLINE_S,
    CHAT_CONNECT_TIMEOUT_S,
    CHAT_FIRST_TOKEN_TIMEOUT_S,
    _BENGALI_SCRIPT_RE,
    _LATIN_RE,
    _BANGLISH_LANE_KEYWORDS,
    _spark_prefers_gemini,
    _api_fallback_enabled,
    _DEFAULT_ROUTE_BUDGET_S,
    RELAY_MIN_TIMEOUT_S,
    _route_budget_s,
    _route_deadline_for,
    _first_token_timeout_for,
    _connect_timeout_for,
    _VISION_ROUTE_DEADLINE_DEFAULT_S,
    _VISION_FIRST_TOKEN_DEFAULT_S,
    _vision_route_deadline_s,
    _vision_first_token_s,
    _vision_connect_s,
    _SAFE_STREAM_ERROR_RES,
    _safe_stream_error,
    CHAT_STREAM_HEARTBEAT_CEILING_S,
    _aiter_stream_first_token,
    _optional_int_env,
    _adaptive_routes,
    _extract_user_id,
    _extract_registered_user_id,
    _tool_loop_upstream,
    _run_server_tool_loop,
    _execute_chat_completion,
    _core_api_base,
    _forward_agent_request,
    _fetch_untrusted_web_contexts,
)


# বাংলা: engine মডিউলে সরলেও app.py-র নিজের লগিং চালু রাখতে হবে — এই
# logger-ই ring-buffer handler ধরে, আর app.py-তেই অন্যান্য route লগ করে।
logger = logging.getLogger("supremeai.gateway")

log_ring_buffer = RingBufferLogHandler(maxlen=1000)
log_ring_buffer.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
logger.addHandler(log_ring_buffer)
logging.getLogger().addHandler(log_ring_buffer)





try:
    from service.adaptive_routing import RouteState
except ImportError:  # pragma: no cover - package-relative fallback
    from gateway.service.adaptive_routing import RouteState



from contextlib import asynccontextmanager


@asynccontextmanager
async def _gateway_lifespan(gateway_app: FastAPI):
    """Lifespan handler — replaces the deprecated @app.on_event hooks.

    Startup: hydrate Infisical vault keys, start the discovery + relay health
    loops, and name the transport that will actually serve web engines.
    Shutdown: cancel those loops and close pooled stealth HTTP clients.
    """
    await _on_startup()
    try:
        yield
    finally:
        await _close_stealth_http_client()


app = FastAPI(title="SupremeAI API Gateway", version=resolve_version(), docs_url=None, redoc_url=None, openapi_url=None, lifespan=_gateway_lifespan)  # docs lockdown completion: the openapi_url default served the full route inventory (incl. admin route names) unauthenticated.


async def hydrate_vault_secrets() -> int:
    """Hydrates multi-cloud API keys from Infisical Production Vault into os.environ and squad."""
    import httpx
    # Security hardening (audit 2026-11-11): vault credentials must never live in
    # source. The previous literal fallbacks leaked a working universal-auth
    # client_id/client_secret/workspace_id to anyone with repo read access.
    # Missing env vars now simply skip vault hydration (fail-closed for secrets).
    client_id = os.getenv("INFISICAL_CLIENT_ID", "").strip()
    client_secret = os.getenv("INFISICAL_CLIENT_SECRET", "").strip()
    workspace_id = (os.getenv("INFISICAL_WORKSPACE_ID", "") or os.getenv("INFISICAL_PROJECT_ID", "")).strip()
    if not client_id or not client_secret or not workspace_id:
        return 0
    environment = os.getenv("INFISICAL_ENV", "prod").strip() or "prod"
    base_url = os.getenv("INFISICAL_API_URL", "https://app.infisical.com").rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            login_resp = await client.post(
                f"{base_url}/api/v1/auth/universal-auth/login",
                json={"clientId": client_id, "clientSecret": client_secret},
            )
            login_resp.raise_for_status()
            token = login_resp.json().get("accessToken")
            if not token:
                # #3246 fail-loud: credentials accepted but no token issued means the
                # gateway boots with ZERO vault keys and every chat then 502s with
                # "all providers unavailable" — that must not look like a healthy
                # boot. (The pre-fix code returned 0 silently; hydration drift was
                # invisible in logs.)
                logger.error(
                    "Infisical hydration FAILED: universal-auth login returned no accessToken "
                    "— gateway starts WITHOUT vault keys; chat will be unavailable"
                )
                return 0
            url = f"{base_url}/api/v3/secrets/raw"
            params = {"workspaceId": workspace_id, "environment": environment, "secretPath": "/"}
            resp = await client.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
            resp.raise_for_status()
            secrets = resp.json().get("secrets", [])
            loaded = 0
            for s in secrets:
                k = s.get("secretKey")
                v = s.get("secretValue")
                if k and v and (
                    k == "SUPREMEAI_FREE_ROUTE_POLICY"
                    or any(term in k for term in ("KEY", "TOKEN", "SECRET", "STEALTH"))
                ):
                    os.environ[k] = v
                    loaded += 1
            if squad and loaded > 0:
                squad.reload_squad()
                logger.info(f"Hydrated {loaded} vault keys. Squad active with {squad.stats().get('total_healthy_keys', 0)} healthy keys.")
            return loaded
    except Exception as exc:
        # #3246 fail-loud: a hydration exception benches the whole squad for the
        # process lifetime — an ERROR line (not a warning) is the honest signal,
        # with the exception class so the cause is visible from Render logs alone.
        logger.error(
            "Startup Infisical hydration FAILED (%s): %s — gateway starts WITHOUT vault keys; "
            "chat will be unavailable until redeploy/retry",
            type(exc).__name__, exc,
        )
        return 0


async def _on_startup():
    from . import memory_store as _memory_store
    from . import storage as _storage
    from .free_model_discovery import discovery_loop
    from .web_engine_health import web_engine_health_loop

    # Schema creation is lazy (no import-time DB I/O); initialise explicitly here.
    _storage.init_db()
    _memory_store.init_db()

    await hydrate_vault_secrets()
    # One catalog refresh loop; do not send periodic or per-error inference probes.
    app.state.discovery_task = asyncio.create_task(discovery_loop(squad))
    # One latency ingest loop for the web relay: the pool ranks by latency, and
    # the relay already measures it per engine. Read-only, no inference, no quota.
    app.state.web_engine_task = asyncio.create_task(web_engine_health_loop(squad))
    # Which relay the web engines will actually be dispatched to, named once at
    # startup. A deploy whose env var is misspelled used to look identical to a
    # working one until the first request 404'd.
    transport = transport_report()
    if transport["configured"]:
        logger.info(
            "Web relay transport: %s (from %s)", transport["base_url"], transport["source_env"]
        )
    else:
        logger.warning(
            "Web relay transport: %s — no relay env var set (checked %s); "
            "web engines will fail outside a local laptop",
            transport["base_url"],
            ", ".join(RELAY_BASE_URL_ENVS),
        )
    if transport["rejected_envs"]:
        logger.warning("Ignored relay env vars (not usable as a base URL): %s", transport["rejected_envs"])


# Registry lookups live in .registry_lookup (shared with auth_verification).
try:
    from service.registry_lookup import _registry_origin, _registry_url
except ImportError:
    from gateway.service.registry_lookup import _registry_origin, _registry_url  # type: ignore[no-redef]


# CORS setup for Studio and web agents - Restricted origins (no wildcard with credentials)
#
# The canonical Studio origin comes from the registry, not from a literal here:
# config/service_registry.yaml declares `frontend` as platform=cloudflare with
# production_url https://studio.supremeai.lat, and the Vercel/pages.dev hosts
# below were listed INSTEAD of it — so the deployed frontend's real origin was
# the one origin missing from the allowlist, while retired ones were allowed.
# `_registry_origin` comes from .registry_lookup (split out of this module).
_default_cors = [
    # বাংলা মন্তব্য: ক্যানোনিকাল Studio অরিজিন সরাসরি config/service_registry.yaml (_registry_origin) থেকে আসে; ডুপ্লিকেট লিটারাল রাখা যাবে না।
    *filter(None, [_registry_origin("frontend")]),
    "https://supremeai-studio.paykaribazaronline.workers.dev",
    "https://supremeai.live",
    "https://studio.supremeai.lat",
    "http://localhost:3000",
    "http://localhost:5173",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:5173",
]
# বাংলা মন্তব্য (prod-audit P2): credentialed CORS allowlist-এ localhost entry production-এ
# থাকা উচিত নয় (malicious-local-server scenario) — regex পথ আগেই env-gated ছিল
# (_default_cors_regex), explicit list-টাও একই নিয়মে production/staging-এ ফিল্টার করুন।
_cors_runtime_env_early = os.getenv("ENVIRONMENT", os.getenv("ENV", "production")).strip().lower()
if _cors_runtime_env_early in {"production", "staging"}:
    _default_cors = [
        _origin for _origin in _default_cors
        if "localhost" not in _origin and "127.0.0.1" not in _origin
    ]
_studio_preview = os.getenv("STUDIO_FRONTEND_URL", "").strip()
if _studio_preview and _studio_preview not in _default_cors:
    _default_cors.append(_studio_preview)

def _parse_cors_origins(raw: str) -> list[str]:
    """Parse CORS_ORIGINS as a JSON array of origins or a comma-separated list."""
    raw = (raw or "").strip()
    if not raw:
        return []
    if raw.startswith("["):
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            logger.warning("Ignoring invalid CORS_ORIGINS JSON (%s)", type(exc).__name__)
            return []
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if isinstance(item, str) and str(item).strip()]
        return []
    return [o.strip() for o in raw.split(",") if o.strip()]


_cors_env = os.getenv("CORS_ORIGINS", "")
if _cors_env.strip():
    allowed_origins = list(dict.fromkeys(_parse_cors_origins(_cors_env) + _default_cors))
else:
    allowed_origins = _default_cors

# Way 28: bind one correlation id per request (echoed on responses; usable in logs).
from gateway.middleware.correlation_id import CorrelationIdMiddleware

app.add_middleware(CorrelationIdMiddleware)

# Audit P1-12 fix: plain http is only trusted for local development hosts.
# The default origin regex matches localhost/127.0.0.1 only. The previous
# default additionally matched EVERY `*.supremeai-studio.pages.dev` subdomain —
# i.e. any branch preview deployment could make credentialed cross-origin
# requests. Preview origins that legitimately need this must now be opted in
# explicitly via CORS_ORIGIN_REGEX (plus their exact Origin in CORS_ORIGINS).
# বাংলা মন্তব্য: production/staging-এ ডিফল্টভাবে localhost regex বন্ধ রাখা হচ্ছে (SA-17);
# শুধু local/dev/test এনভায়রনমেন্টে বা explicitly CORS_ORIGIN_REGEX দিলে চালু হবে।
_cors_runtime_env = os.getenv("ENVIRONMENT", os.getenv("ENV", "production")).strip().lower()
_default_cors_regex = (
    r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$"
    if _cors_runtime_env in {"local", "development", "dev", "test", "testing"}
    else ""
)
_cors_origin_regex = os.getenv("CORS_ORIGIN_REGEX", _default_cors_regex).strip()

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=_cors_origin_regex or None,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Accept",
        "Origin",
        "Referer",
        "X-SupremeAI-Key",
        "x-supremeai-key",
        "X-Guest-Mode",
        "X-Forwarded-For",
        "X-Correlation-ID",
        "X-Device-Fingerprint",
        "X-CSRF-Token",
        "X-Request-ID",
        "X-JIT-OTP",
        "X-Requested-With",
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
        # Without this the browser hides Server-Timing from JS (DevTools still
        # shows it), so a dashboard could not render latency without this line.
        "Server-Timing",
    ],
)
# বাংলা মন্তব্য: #1036 ফিক্স — বৈধ ACAO ম্যাচ ছাড়া Access-Control-Allow-Credentials কখনো পাঠানো হবে না
try:
    from gateway.service.cors_guard import GatewayStrictCorsMiddleware
except ImportError:
    from service.cors_guard import GatewayStrictCorsMiddleware
app.add_middleware(GatewayStrictCorsMiddleware)

# Issue #1728: baseline security headers (HSTS/XCTO/XFO/CSP-report-only) on every
# response. Added LAST so it mounts OUTERMOST (Starlette add_middleware prepends):
# request flow Sec -> CORS -> Corr -> routes, so every response — CORS preflight
# included — gets stamped. Pure-ASGI header injection never touches the SSE body.
from gateway.middleware.security_headers import SecurityHeadersMiddleware

app.add_middleware(SecurityHeadersMiddleware)

# Server-Timing on EVERY response, failure paths included. The chat handler
# attaches a detailed stage trace (auth/persist/context/route/upstream) on its
# ~4 success exits, but the ~12 `raise HTTPException` exits (400/401/502/503)
# carried no timing at all — so the requests you most need to attribute were the
# only ones that were invisible. This middleware fills the gap and preserves the
# route-level trace verbatim when one already exists. Added AFTER security
# headers so it mounts outermost: nothing may short-circuit ahead of it.
from gateway.middleware.server_timing import ServerTimingMiddleware, timing_header_for_scope

app.add_middleware(ServerTimingMiddleware)

# বাংলা মন্তব্য: গেটওয়ে মেট্রিক্স ও Grafana Cloud OTLP পুশ সংযুক্ত করা হলো
from gateway.metrics_exporter import (
    record_request as _record_gateway_metric,
    render_metrics as _render_gateway_metrics,
    start_otlp_metrics_background_pusher as _start_otlp_pusher,
)


@app.middleware("http")
async def _gateway_metrics_middleware(request: Request, call_next):
    start = time.time()
    response = await call_next(request)
    try:
        _record_gateway_metric(request.method, request.url.path, response.status_code, time.time() - start)
    except Exception as exc:
        logger.debug("Gateway metric recording failed (%s)", type(exc).__name__)
    return response


@app.get("/metrics")
async def _prometheus_metrics(request: Request):
    """Expose Prometheus metrics for scraping (optional METRICS_SCRAPE_TOKEN guard).

    The scrape token is accepted ONLY via the ``x-metrics-token`` header —
    credentials in URLs leak into access logs and browser history.
    """
    expected = (os.getenv("METRICS_SCRAPE_TOKEN") or "").strip()
    if expected:
        supplied = (request.headers.get("x-metrics-token") or "").strip()
        if supplied != expected:
            return Response(status_code=403, content="forbidden")
    body, ctype = _render_gateway_metrics()
    return Response(content=body, media_type=ctype)


_start_otlp_pusher()


@app.exception_handler(PreferenceStoreUnavailable)
async def _preference_store_unavailable(request: Request, exc: PreferenceStoreUnavailable):
    return JSONResponse(status_code=503, content={"detail": "Account preference storage is temporarily unavailable.", "persisted": False})


# ── CWE-209 exception-surface hardening (issue #1840) ────────────────────────
# বাংলা মন্তব্য: exception-বার্তা কখনো response-body-তে যাবে না। body-তে যাবে কেবল
# whitelist-বদ্ধ ফিক্সড contract literal; আসল exception (type + বার্তা) শুধু লগে যায়।
def _contract_detail(exc: Exception, allowed: tuple[str, ...], fallback: str) -> str:
    logger.warning("%s: %s", type(exc).__name__, exc)
    mapping = {message: message for message in allowed}
    return mapping.get(str(exc), fallback)


_REGISTER_CONFLICT_ALLOWED = (
    "Valid email address is required",
    "Password must be at least 6 characters",
    "Email already registered",
)

_CONVERSATION_ACCESS_ALLOWED = (
    "Conversation owner is required",
    "Conversation is not owned by this user",
    "Conversation access denied",
)


@app.exception_handler(PreferenceValidationError)
async def _preference_validation_error(request: Request, exc: PreferenceValidationError):
    # বাংলা মন্তব্য: body-তে কেবল client_message (ফিক্সড literal) — str(exc) নয় (issue #1840)।
    return JSONResponse(
        status_code=400,
        content={"detail": getattr(exc, "client_message", "Invalid preference payload."), "persisted": False},
    )


@app.exception_handler(Exception)
async def _unhandled_exception_with_timing(request: Request, exc: Exception) -> JSONResponse:
    """Turn an unhandled crash into an attributable 500.

    Starlette answers an unhandled exception with ``ServerErrorMiddleware``,
    which is mounted OUTSIDE every user middleware — measured stack order:
    ``ServerErrorMiddleware > SecurityHeaders > ServerTiming > ExceptionMiddleware``.
    So no middleware can stamp that response, and a crash used to be the one
    case with no ``Server-Timing`` at all.

    Registering a global ``Exception`` handler moves the response *inside* the
    stack (a handler route inside ``ExceptionMiddleware``), where the clock this
    middleware stashed on the scope is still readable. The body and status stay
    byte-identical to what Starlette sent before — this adds a header, nothing
    else — and re-raises nothing, so error semantics are unchanged.
    """
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal Server Error"},
        headers=timing_header_for_scope(request.scope),
    )


# Telegram Inbound Webhook Listener
app.include_router(telegram_router)

# Native Admin Authentication Router (Zero-Firebase)
try:
    from service.admin_auth import router as admin_auth_router
except ImportError:
    try:
        from gateway.service.admin_auth import router as admin_auth_router
    except ImportError:
        try:
            from admin_auth import router as admin_auth_router
        except ImportError:
            admin_auth_router = None

if admin_auth_router is not None:
    app.include_router(admin_auth_router)

# Frontend compatibility (admin dashboard full coverage)
try:
    from service.frontend_compat import router as fe_compat_router
except ImportError:
    try:
        from gateway.service.frontend_compat import router as fe_compat_router
    except ImportError:
        # B2 (#2074): the `gateway.frontend_compat` shim was deleted — it only
        # star-imported this module, so there is nothing left to fall back to.
        fe_compat_router = None
if fe_compat_router is not None:
    app.include_router(fe_compat_router)

# Native Passkey / WebAuthn Biometric Router (Fingerprint/TouchID/FaceID)
try:
    from service.passkey_auth import router as passkey_auth_router
except ImportError:
    try:
        from gateway.service.passkey_auth import router as passkey_auth_router
    except ImportError:
        try:
            from passkey_auth import router as passkey_auth_router
        except ImportError:
            passkey_auth_router = None

if passkey_auth_router is not None:
    app.include_router(passkey_auth_router)


# Epistemic router (ChronoFact/SPINE patterns): tool pruning, memory gate, model horizon.
try:
    from service.epistemic_router import router as epistemic_router
except ImportError:
    try:
        from gateway.service.epistemic_router import router as epistemic_router
    except ImportError:
        epistemic_router = None

if epistemic_router is not None:
    app.include_router(epistemic_router)


# Real-time cross-platform sync hub — root-fix. The live sync routes used to
# exist ONLY in the public repo's Express server (src/server/routes/sync.ts),
# which is not the deployed production API; the Cloudflare Pages proxy forwards
# /api/* here, so upstream sync calls 404'd and every client silently fell back
# to degraded edge-cache mode. Contract parity with the Express hub: same LWW
# (epoch-ms) rules, SSE fan-out, and platform_settings persistence rows.
try:
    from service.sync_hub import router as sync_hub_router
except ImportError:
    try:
        from gateway.service.sync_hub import router as sync_hub_router
    except ImportError:
        sync_hub_router = None

if sync_hub_router is not None:
    app.include_router(sync_hub_router)

# ── Zero-bundle JIT UI translation bridge (/api/v1/localization/ai-translate): moved to .translation_routes (registered here, route order unchanged) ──
from .route_seam import authed_json_object  # noqa: E402 — shared POST auth/JSON shell (also used by /v1/ui/generate)
from .translation_routes import router as _translation_routes_router  # noqa: E402
from .translation_routes import (  # noqa: E402,F401 — re-export for remaining app code and tests
    TranslationRequest,
    _LANG_CODE_RE,
    _LOCAL_TRANSLATION_CACHE,
    _MAX_LOCAL_TRANSLATION_ENTRIES,
    _put_local_translation,
    dynamic_ai_translate,
)
app.include_router(_translation_routes_router)

# ── L1-L4 dynamic configuration control plane (/api/v1/config/layers): moved to .config_layer_routes (registered here, route order unchanged) ──
from .config_layer_routes import router as _config_layer_routes_router  # noqa: E402
from .config_layer_routes import (  # noqa: E402,F401 — re-export for remaining app code and tests
    ALLOWED_DYNAMIC_CONFIG_KEYS,
    LayerOverrideRequest,
    _L3_DYNAMIC_OVERRIDES,
    _assert_config_layer_operator,
    get_config_layers,
    rollback_config_layer,
    update_config_layer,
)
app.include_router(_config_layer_routes_router)



# Client/guest/operator credential verification lives in .auth_verification
# (God-file split, 2026-11-24) — re-imported here so existing importers and
# monkeypatch targets (service.app.<name>) keep working unchanged.
try:
    from service.auth_verification import (
        GUEST_RATE_LIMIT_PER_MIN,
        OPERATOR_KEYS,
        SUPERADMIN_KEY,
        _GUEST_BUCKET_CAP,
        _GUEST_COOKIE,
        _GUEST_TOKENS,
        _GUEST_WINDOW_SECONDS,
        _client_ip,
        _client_origin,
        _client_referer,
        _extract_token,
        _guest_hits,
        _guest_rate_limit,
        _is_admin_principal,
        _is_guest_cost_guard_signal,
        _is_verified_guest,
        _issue_guest_token,
        _issue_signed_token,
        _issue_signed_token_with_ttl,
        _require_operator_key,
        _studio_hosts,
        _verify_client_auth,
    )
except ImportError:
    from gateway.service.auth_verification import (
        GUEST_RATE_LIMIT_PER_MIN,
        OPERATOR_KEYS,
        SUPERADMIN_KEY,
        _GUEST_BUCKET_CAP,
        _GUEST_COOKIE,
        _GUEST_TOKENS,
        _GUEST_WINDOW_SECONDS,
        _client_ip,
        _client_origin,
        _client_referer,
        _extract_token,
        _guest_hits,
        _guest_rate_limit,
        _is_admin_principal,
        _is_guest_cost_guard_signal,
        _is_verified_guest,
        _issue_guest_token,
        _issue_signed_token,
        _issue_signed_token_with_ttl,
        _require_operator_key,
        _studio_hosts,
        _verify_client_auth,
    )

# ── Personal memory consent routes (/api/v1/personal-memory): moved to .personal_memory_routes (registered here, route order unchanged) ──
from .personal_memory_routes import router as _personal_memory_routes_router  # noqa: E402
from .personal_memory_routes import (  # noqa: E402,F401 — re-export for remaining app code and tests
    PERSONAL_MEMORY_POLICY,
    PersonalMemoryConsentRequest,
    personal_memory_consent,
    personal_memory_delete,
    personal_memory_get,
)
app.include_router(_personal_memory_routes_router)


# ── Liveness & Readiness Probes ──────────────────────────────────────────────

# Stealth relay DNS capability state (cached, TTL-refreshed). Oct-23 lesson:
# chat_ready used to mean "the env var is non-empty", so the gateway reported
# ready for DAYS while the configured hostname failed DNS ([Errno -2]) and every
# chat reply died in 0.1s. /readyz now verifies the configured host actually
# resolves before declaring capability; /health exposes the same state without
# ever failing (liveness semantics unchanged).
_STEALTH_DNS_TTL_SECONDS = float(os.getenv("STEALTH_DNS_CHECK_TTL", "60"))
_stealth_dns_state: dict = {"ok": None, "checked_at": 0.0, "detail": "not checked yet"}


def _stealth_target_host() -> str:
    """Hostname of the normalized STEALTH_WEBHOOK_URL ('' when unconfigured)."""
    if not STEALTH_WEBHOOK_URL:
        return ""
    try:
        from urllib.parse import urlsplit
        normalized = normalize_stealth_url(STEALTH_WEBHOOK_URL)
        if not normalized:
            return ""
        host = urlsplit(normalized if "://" in normalized else "http://" + normalized).hostname or ""
        return host
    except Exception:  # noqa: BLE001 — probe must never crash the caller
        return ""


async def _stealth_dns_snapshot(force: bool = False) -> dict:
    """TTL-cached DNS reachability verdict for the configured relay host.

    getaddrinfo runs in the default executor (never blocks the loop) and is
    bounded by wait_for so a broken resolver cannot stall /readyz.
    """
    host = _stealth_target_host()
    now = time.time()
    if not host:
        return {"ok": None, "checked_at": 0.0, "detail": "STEALTH_WEBHOOK_URL not configured"}
    if not force and _stealth_dns_state["checked_at"] and (now - _stealth_dns_state["checked_at"]) < _STEALTH_DNS_TTL_SECONDS:
        return dict(_stealth_dns_state)
    loop = asyncio.get_running_loop()

    def _short(h: str) -> str:
        parts = h.split(".")
        return f"{h[:4]}…{'.'.join(parts[-2:])}" if "." in h else h

    try:
        infos = await asyncio.wait_for(
            loop.run_in_executor(None, lambda: socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)),
            timeout=4.0,
        )
        _stealth_dns_state.update(ok=True, checked_at=now, detail=f"resolved {len(infos)} addr(s) for {_short(host)}")
    except asyncio.TimeoutError:
        _stealth_dns_state.update(ok=False, checked_at=now, detail="DNS lookup timed out (possible resolver outage)")
    except socket.gaierror as exc:
        # বাংলা মন্তব্য: raw gaierror টেক্সটে unmasked host থাকতে পারে (#1902 redaction) — কেবল exception শ্রেণি (issue #1840)।
        logger.warning("stealth DNS probe gaierror for %s: %s", _short(host), exc)
        _stealth_dns_state.update(ok=False, checked_at=now, detail=f"host {_short(host)} does not resolve ({type(exc).__name__}) — fix Infisical STEALTH_WEBHOOK_URL")
    except Exception as exc:  # noqa: BLE001
        logger.warning("stealth DNS probe failed: %s: %s", type(exc).__name__, exc)
        _stealth_dns_state.update(ok=False, checked_at=now, detail=f"DNS probe error: {type(exc).__name__}")
    return dict(_stealth_dns_state)


# Audit 2026-11-19 (#2): /healthz is process liveness by contract, but /readyz
# used to answer "ready" from configuration alone even while the configured L2
# cache tier (Upstash REST) was quota-exhausted or unreachable. Probe the
# dependency the gateway actually configured, cache the verdict for a short TTL,
# and never let the probe raise into the readiness route.
_READINESS_DEPENDENCY_TTL_SECONDS = float(os.getenv("READINESS_DEPENDENCY_TTL_SECONDS", "30"))
_upstash_readiness_state: dict = {"ok": None, "checked_at": 0.0}


async def _probe_upstash_redis(url: str, token: str) -> bool:
    """True only when the configured Upstash REST tier answers PING."""
    import httpx

    async with httpx.AsyncClient(timeout=1.5) as client:
        resp = await client.get(f"{url}/ping", headers={"Authorization": f"Bearer {token}"})
    return resp.status_code == 200


async def _upstash_readiness_snapshot() -> bool | None:
    """TTL-cached L2 cache verdict; None means no Upstash tier is configured.

    # বাংলা মন্তব্য: একক প্রাইমারি ক্লাস্টারের বদলে কনফিগার করা সবগুলো Upstash টিয়ারের মধ্যে অন্তত ১টি সুস্থ থাকলে কিংবা L1 ইন-মেমরি ক্যাশ সচল থাকলে /readyz কখনোই 503 দেবে না (যাতে একটি Redis ক্লাস্টারের কোটা শেষ হলে Render পুরো গেটওয়ে বন্ধ না করে দেয়)।
    """
    from gateway.service.cache import _UPSTASH_TIERS

    configured_tiers: list[tuple[str, str]] = []
    for url_env, tok_env in _UPSTASH_TIERS:
        u = os.getenv(url_env, "").strip().rstrip("/")
        t = os.getenv(tok_env, "").strip()
        if u and len(t) >= 8:
            configured_tiers.append((u, t))
    if not configured_tiers:
        return None
    now = time.time()
    if (
        _upstash_readiness_state["checked_at"]
        and (now - _upstash_readiness_state["checked_at"]) < _READINESS_DEPENDENCY_TTL_SECONDS
    ):
        return _upstash_readiness_state["ok"]
    ok = False
    for u, t in configured_tiers:
        try:
            if await _probe_upstash_redis(u, t):
                ok = True
                break
        except Exception:  # noqa: BLE001 - readiness probes never raise
            continue
    _upstash_readiness_state.update(ok=ok, checked_at=now)
    return ok


def _chat_capability_ready() -> bool:
    """#3246: chat_ready-র সত্যি মানে — env-var উপস্থিতি নয়, প্রকৃত provider ক্ষমতা।

    squad-এ কোনো key configure থাকলে ≥1 healthy key-ই শর্ত (সব key benched/cooling
    হলে chat 502 হয় — তখন chat_ready:true বলা false-healthy)। কোনো key-ই configure
    না থাকলে stealth-only deployment: পুরনো stealth-signal-এ fallback (আচরণ অপরিবর্তিত)।
    """
    try:
        stats = squad.stats() if squad else {"total_keys": 0, "total_healthy_keys": 0}
    except Exception:  # noqa: BLE001 - health probe must never raise
        stats = {"total_keys": 0, "total_healthy_keys": 0}
    if stats.get("total_keys", 0) > 0:
        return stats.get("total_healthy_keys", 0) > 0
    return bool(STEALTH_WEBHOOK_URL)


@app.api_route("/", methods=["GET", "HEAD"])
async def public_root():
    """Public landing status (#1729): exactly the four consumer-relevant fields.

    HEAD support on this route predates this slice (#1728's header lane) and is
    preserved. The former root payload doubled as an operator dashboard (key
    inventory, provider topology, stealth posture, per-account web-session detail)
    - a reconnaissance gift on the advertised public hostname. Fleet detail moved
    to GET /internal/status behind a strict credential gate; contracts that only
    check HTTP 200 are unaffected (status contract: docs/CONSUMERS.md).
    """
    return assert_no_operator_fields(
        build_public_root_payload(chat_ready=_chat_capability_ready())
    )


# বাংলা মন্তব্য (#3149): প্রোব-পথে GET+HEAD একসাথে — UptimeRobot-এর HEAD প্রোব `@app.get`-এ 405 খেত; api_route রূপটাই DRY।
@app.api_route("/health", methods=["GET", "HEAD"])
@app.api_route("/healthz", methods=["GET", "HEAD"])
@app.api_route("/api/health", methods=["GET", "HEAD"])
@app.api_route("/api/v1/health", methods=["GET", "HEAD"])
@app.api_route("/v1/health", methods=["GET", "HEAD"])
async def health_check():
    """Unauthenticated liveness probe. Always 200 OK when service is running.

    Redacted (#1729): fleet inventory, stealth posture and web-session detail no
    longer ship on the public probe surface - only the liveness fields watchdogs
    consume. Probe contract preserved: HTTP 200, no auth, status="healthy"
    (docs/CONSUMERS.md pins HTTP-status branching, not body fields). chat_ready
    now reflects real provider capability (#3246) instead of env presence.
    Full operator detail: GET /internal/status with a key.
    """
    return assert_no_operator_fields(
        build_liveness_payload(
            status="healthy",
            service_name="supremeai-api",
            version=resolve_version(),
            chat_ready=_chat_capability_ready(),
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
    )


@app.api_route("/release", methods=["GET", "HEAD"])
async def release_info():
    """Safe deployment identity endpoint (run 41918034520).

    HTTP 200 alone is only PROCESS_ALIVE. This exposes the running commit SHA
    so an external verifier can distinguish VERIFIED from STALE/UNKNOWN. No
    secrets are exposed.
    """
    # বাংলা মন্তব্য (#1050): আলাদা কমিট-env ক্রম নয় — core SSOT-র gateway-মিরর
    # (gateway ইমেজে core নেই; parity টেস্ট দুটোকে এক রাখে)।
    from .release_info import build_release_payload

    return {
        **build_release_payload(started_at=_GATEWAY_STARTED_AT),
        "uptime_seconds": round(max(0.0, time.monotonic() - _GATEWAY_STARTED_MONOTONIC), 3),
        "capabilities": {
            "gateway": "registered",
            "database": "unknown",
            "orchestrator": "unknown",
            "browser": "unknown",
        },
    }


@app.get("/internal/status")
async def internal_status(
    request: Request, x_supremeai_key: Optional[str] = Header(default=None)
):
    """Operator-grade fleet status (#1729) - requires a valid gateway key.

    Same payload shape the public root used to leak, so existing operator
    dashboards only change the URL. Gate is _require_operator_key: HMAC
    sk-supreme-... keys or configured env keys, NO guest pass-through,
    fail-closed when no keys are configured.
    """
    if not _require_operator_key(request, x_supremeai_key):
        return JSONResponse(
            status_code=401,
            content={
                "error": {
                    "message": "operator fleet status requires a valid gateway key",
                    "type": "authentication_error",
                }
            },
        )
    telemetry = squad.stats() if squad else {"total_keys": 0, "total_healthy_keys": 0, "providers": {}}
    try:
        stealth_dns = await _stealth_dns_snapshot()
    except Exception:  # noqa: BLE001 - operator status must not crash on probe errors
        stealth_dns = {"ok": None, "checked_at": 0.0, "detail": "probe error"}
    return {
        "status": "healthy",
        "service_name": "supremeai-api",
        "version": "2.0.0",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total_keys": telemetry["total_keys"],
        "total_healthy_keys": telemetry["total_healthy_keys"],
        # Per-provider fleet map incl. per-slot bench forensics (#3246): with the
        # live chat down, this is where an operator reads WHICH key is benched and
        # WHY (auth/rate_limit/payment/server_error + cooldown remaining) without
        # grepping Render logs. Operator-gated surface only; "provider_detail" is
        # listed in OPERATOR_ONLY_FIELDS so it structurally cannot drift back to
        # the public probes.
        "provider_detail": telemetry.get("providers", {}),
        "chat_ready": _chat_capability_ready(),
        "stealth_priority1_configured": bool(STEALTH_WEBHOOK_URL),
        "stealth_dns": stealth_dns,
        "web_transport": transport_report(),
        "web_sessions_active": bool(web_bridge and web_bridge.has_active_accounts),
        "web_session_status": web_bridge.status() if web_bridge else {},
        "webhook_scout": webhook_scout.get_status() if webhook_scout else {},
        "telegram_webhook_configured": bool(os.getenv("TELEGRAM_BOT_TOKEN")),
        "active_providers": [
            p for p, data in telemetry.get("providers", {}).items() if data.get("healthy", 0) > 0
        ],
    }


@app.get("/webhook/scout/status")
@app.get("/api/v1/webhook/scout")
async def webhook_scout_status(
    request: Request, x_supremeai_key: Optional[str] = Header(default=None)
):
    """Returns live fleet status of all Webhook & Multi-AI Session slots.

    Auth-gated (#1729): this sibling route leaked the same operator-grade
    fleet detail as the old public root; the same strict key gate applies
    (no guest pass-through, fail-closed).
    """
    if not _require_operator_key(request, x_supremeai_key):
        return JSONResponse(
            status_code=401,
            content={
                "error": {
                    "message": "webhook scout fleet status requires a valid gateway key",
                    "type": "authentication_error",
                }
            },
        )
    if not webhook_scout:
        return {"status": "unavailable", "detail": "Webhook Scout not initialized"}
    return webhook_scout.get_status()


@app.api_route("/readyz", methods=["GET", "HEAD"])
async def readiness_check():
    """Configuration-based capability signal; no private provider details or inference."""
    timestamp = datetime.now(timezone.utc).isoformat()
    if await _upstash_readiness_snapshot() is False:
        return JSONResponse(
            status_code=503,
            content=build_readiness_payload(
                "degraded",
                False,
                timestamp,
                reason="configured cache dependency unavailable",
            ),
        )
    if squad and squad.get_candidate_slots():
        return build_readiness_payload("ready", True, timestamp)
    # বাংলা (#3246): squad-এ key configure আছে কিন্তু কোনো eligible candidate নেই
    # (সব benched/cooling/ineligible) → provider-path মৃত। এই অবস্থায় stealth DNS
    # ভালো হলেও ready বলা false-healthy ছিল (লাইভ chat 502 অথচ সবুজ মনিটরিং)।
    # stealth fallback শুধু stealth-only deployment-এ প্রযোজ্য (কোনো squad key নেই)।
    if squad:
        try:
            squad_total_keys = squad.stats().get("total_keys", 0)
        except Exception:  # noqa: BLE001 - readiness probes never raise
            squad_total_keys = 0
        if squad_total_keys > 0:
            return JSONResponse(
                status_code=503,
                content=build_readiness_payload(
                    "degraded",
                    False,
                    timestamp,
                    reason="no eligible healthy provider key available",
                ),
            )
    if STEALTH_WEBHOOK_URL:
        stealth_dns = await _stealth_dns_snapshot()
        if stealth_dns.get("ok") is not False:
            return build_readiness_payload("ready", True, timestamp)
        reason = "chat reply path host does not resolve — operator detail behind the key-gated /internal/status"
    else:
        reason = "chat reply path not configured or no approved route available"
    return JSONResponse(
        status_code=503, content=build_readiness_payload("degraded", False, timestamp, reason=reason),
    )


# Graceful shutdown: close pooled stealth HTTP client
async def _close_stealth_http_client():
    for attribute in ("discovery_task", "web_engine_task"):
        if task := getattr(app.state, attribute, None):
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            setattr(app.state, attribute, None)
    with suppress(RuntimeError): await close_stealth_client()  # বাংলা: SIGTERM loop-closed গার্ড


@app.get("/api/config/public")
@app.get("/api/config/public/branding")
async def get_public_config():
    """Provides public defaults and branding for SupremeAI Studio without authentication.

NOTE: The feature flags below are PRESENTATION METADATA only. They MUST NOT be
used as a security boundary. Authorization, quota enforcement and cost guards
are enforced server-side regardless of these values. Clients that gate on these
flags are doing so at their own risk.
"""
    return {
        "status": "ready",
        "app": "SupremeAI Studio",
        "version": "2.0.0",
        "maxConcurrency": 5,
        "features": {
            "selfHealing": True,
            "costGuard": False,
            "guestChat": True,
        },
        "branding": {
            "appName": "SupremeAI",
            "tier": "Turbo",
            "theme": "cosmic-dark",
        },
    }

# ── Preference SSE stream (/api/preferences/{user_id}/stream) + /api/v1/live: moved to .preference_stream_routes (registered here, route order unchanged) ──
from .preference_stream_routes import router as _preference_stream_routes_router  # noqa: E402
from .preference_stream_routes import (  # noqa: E402,F401 — re-export for remaining app code and tests
    _SSE_IDLE_TIMEOUT_SECONDS,
    _SSE_MAX_PER_USER,
    _register_sse,
    _sse_connections,
    _unregister_sse,
    live_probe,
    stream_preferences,
)
app.include_router(_preference_stream_routes_router)


@app.post("/api/v1/auth/guest")
@app.post("/api/v1/guest/token")
async def issue_guest_trial_token(request: Request):
    """Self-serve guest trial (audit P0-6 fix): issues a signed, short-TTL
    trial token with per-IP rate limiting — no signup required.

    The token is an HMAC-signed ``sk-supreme-guest-*`` key with an embedded
    ``.exp`` claim; it authenticates via ``_is_verified_guest`` and is
    throttled by the guest cost guard on every chat request. Disable by
    setting ``GUEST_TRIAL_ENABLED=0``.
    """
    if os.getenv("GUEST_TRIAL_ENABLED", "1").strip().lower() in ("0", "false", "no"):
        raise HTTPException(status_code=404, detail="Guest trial is disabled")

    allowed, retry_after = _guest_rate_limit(request)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Guest trial rate limit exceeded. Retry after {int(retry_after)}s.",
            headers={"Retry-After": str(int(retry_after) + 1)},
        )

    try:
        ttl = max(60, min(int(os.getenv("GUEST_TOKEN_TTL_SECONDS", "3600")), 86400))
    except ValueError:
        ttl = 3600
    token = _issue_guest_token(ttl_seconds=ttl)

    response = JSONResponse(
        {
            "status": "ok",
            "access_token": token,
            "token_type": "bearer",
            "expires_in": ttl,
            "class": "guest",
            "message": "Trial access granted. Attach this token as a Bearer token or X-SupremeAI-Key header.",
        }
    )
    response.set_cookie(
        _GUEST_COOKIE,
        token,
        max_age=ttl,
        httponly=True,
        samesite="lax",
        secure=os.getenv("ENVIRONMENT", os.getenv("ENV", "")).strip().lower() == "production",
    )
    return response


def _env_admin_emails() -> set[str]:
    """#1590: admin allowlist comes ONLY from env/vault (Infisical).

    Union of SUPREMEAI_ADMIN_LOGIN_EMAIL, ADMIN_EMAILS and ADMIN_EMAIL (each may
    be comma-separated). No address is hardcoded in source; when none is set
    the allowlist is empty and the whitelist path is fail-closed.

    বাংলা মন্তব্য (#3238 ফলো-আপ, live audit 2027-01-01): Infisical vault-এ
    ADMIN_EMAILS প্রায়ই JSON-array string হয়ে থাকে (e.g. ``["a@b.com"]``) —
    শুধু comma-split করলে bracket/quote-সহ raw string-টাই allowlist-এ ঢুকে
    যেত, ফলে /auth/me-র email ফিল্ড পুরো raw array-string রকম আসত এবং
    frontend-এর hasAdminAccess() session-restore-এ ব্যর্থ হত। JSON হলে
    parse করে ক্যানোনিকাল address-গুলো নিই।
    """
    emails: set[str] = set()
    for var in ("SUPREMEAI_ADMIN_LOGIN_EMAIL", "ADMIN_EMAILS", "ADMIN_EMAIL"):
        raw = os.getenv(var, "").strip()
        if not raw:
            continue
        if raw.startswith("[") and raw.endswith("]"):
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = None
            if isinstance(parsed, list):
                candidates = [str(x) for x in parsed]
            else:  # বাংলা মন্তব্য: ভাঙা JSON — একই CSV path-এ ফেলে দাও
                candidates = raw.strip("[]").split(",")
        else:
            candidates = raw.split(",")
        for item in candidates:
            # বাংলা মন্তব্য: email-এ bracket/quote বৈধ নয় — residual [ ] ' " কেটে ফেলা নিরাপদ
            item = item.strip().strip("[]'\"").lower()
            if item:
                emails.add(item)
    return emails


# ── Studio auth routes (/auth/login, /auth/register, /auth/me, /auth/logout):
# moved to .auth_routes (registered here, route order unchanged).
from .auth_routes import router as _auth_routes_router  # noqa: E402
from .auth_routes import (  # noqa: E402,F401 — re-export for remaining app code and tests
    studio_auth_login,
    studio_auth_logout,
    studio_auth_me,
    studio_auth_register,
)
app.include_router(_auth_routes_router)


@app.get("/api/health-aggregation")
async def health_aggregation():
    """
    5-Node Render Fleet Live Health Aggregator.
    Probes all 5 Render nodes in parallel and returns green/yellow/red status for Studio circles.
    """
    # FIX(health 2026-10-24): stale/localhost defaults replaced. Defaults now point
    # only at hosts verified live on 2026-10-24 (api-ulw0, mcp-tower); nodes without
    # a configured URL report "unknown" instead of a meaningless localhost probe.
    # Every URL resolved from config/service_registry.yaml (env always wins).
    # This list used to be half-literal and half-empty: api and tower carried a
    # hardcoded fallback while scraper, primary and worker fell back to "" — so
    # the same endpoint behaved differently depending on which line you read.
    nodes = [
        {"id": sid, "name": name, "url": _registry_url(sid)}
        for sid, name in (
            ("api", "API Gateway"),
            ("scraper", "Scraper Relay"),
            ("mcp", "MCP Control Tower"),
            ("core", "Primary Core Node"),
            ("worker", "Worker Node"),
        )
    ]

    import httpx

    def _candidate_urls(raw_url: str) -> list[str]:
        clean = raw_url.strip().rstrip("/")
        if any(clean.endswith(p) for p in ("/health", "/healthz", "/live", "/ready", "/health/live")):
            return [clean]
        return [f"{clean}/health", clean, f"{clean}/health/live", f"{clean}/healthz"]

    async def _probe_node(client: httpx.AsyncClient, node: dict) -> dict:
        start_t = time.time()
        try:
            # FIX(health 2026-10-24): the old code short-circuited the "api" node to a
            # hardcoded healthy/5ms response WITHOUT any network request (false green).
            # Every configured node is now actually probed; unconfigured nodes are
            # reported honestly as "unknown".
            if not str(node.get("url") or "").strip():
                return {
                    "id": node["id"],
                    "name": node["name"],
                    "status": "unknown",
                    "message": f"{node['name']} probe not configured (set RENDER_{node['id'].upper()}_URL)",
                    "response_time_ms": 0,
                }

            candidates = _candidate_urls(node["url"])
            res_status = None
            last_err = None
            for probe_url in candidates:
                try:
                    r = await client.get(probe_url, headers={"User-Agent": "Mozilla/5.0 (compatible; SupremeAI-HealthProbe/1.0)"})
                    res_status = r.status_code
                    if res_status == 200:
                        break
                except Exception as probe_err:
                    last_err = probe_err

            latency = max(1, int((time.time() - start_t) * 1000))
            if res_status == 200:
                return {
                    "id": node["id"],
                    "name": node["name"],
                    "status": "healthy",
                    "message": f"{node['name']} online ({latency}ms)",
                    "response_time_ms": latency,
                }
            elif res_status is not None and 500 <= res_status < 600:
                return {
                    "id": node["id"],
                    "name": node["name"],
                    "status": "degraded",
                    "message": f"{node['name']} waking up / cold start",
                    "response_time_ms": latency,
                }
            elif res_status is not None:
                return {
                    "id": node["id"],
                    "name": node["name"],
                    "status": "unhealthy",
                    "message": f"{node['name']} returned HTTP {res_status}",
                    "response_time_ms": latency,
                }
            else:
                return {
                    "id": node["id"],
                    "name": node["name"],
                    "status": "degraded",
                    "message": f"{node['name']} sleeping / timeout ({last_err})",
                    "response_time_ms": latency,
                }
        except Exception as e:
            latency = max(1, int((time.time() - start_t) * 1000))
            return {
                "id": node["id"],
                "name": node["name"],
                "status": "degraded",
                "message": f"{node['name']} sleeping / timeout ({e})",
                "response_time_ms": latency,
            }

    async with httpx.AsyncClient(timeout=4.0) as client:
        results = await asyncio.gather(*[_probe_node(client, node) for node in nodes])

    checks = {}
    total_latency = 0
    healthy_count = 0

    for res in results:
        checks[res["id"]] = {
            "name": res["name"],
            "status": res["status"],
            "message": res["message"],
            "response_time_ms": res["response_time_ms"],
        }
        total_latency += res["response_time_ms"]
        if res["status"] == "healthy":
            healthy_count += 1

    return {
        "status": "healthy" if healthy_count >= 3 else "degraded",
        "timestamp": int(time.time()),
        "total_response_time_ms": total_latency,
        "checks": checks,
        "summary": {
            "total_checks": len(nodes),
            "healthy": healthy_count,
            "degraded": len(nodes) - healthy_count,
            "unhealthy": 0,
            "unknown": 0,
        },
    }

# ── OpenAI-compatible /v1/models + /v1/chat/completions: moved to .model_routes (registered here, route order unchanged) ──
from .model_routes import router as _model_routes_router  # noqa: E402
from .model_routes import (  # noqa: E402,F401 — re-export for remaining app code and tests
    chat_completions,
    list_models,
)
app.include_router(_model_routes_router)

# ── OpenAI parity routes (embeddings, moderations, images, stream alias): moved to .openai_parity_routes (registered here, route order unchanged) ──
from .openai_parity_routes import router as _openai_parity_routes_router  # noqa: E402
from .openai_parity_routes import (  # noqa: E402,F401 — re-export for remaining app code and tests
    _read_json_body,
    create_embeddings,
    create_image_generation,
    create_moderation,
    stream_chat_alias,
)
app.include_router(_openai_parity_routes_router)


@app.post("/api/v1/capabilities/execute")
@app.post("/v1/capabilities/execute")
async def execute_capability_alias(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key")
):
    """Compatibility alias for controlPlane.executeCapability (satellite supremeai-studio).
    Fulfills CapabilityExecutionResult contract without 404.

    HONESTY NOTE: this endpoint does NOT execute any capability/tool — it relays
    the prompt through the normal chat completion pipeline and echoes the text.
    Clients needing real capability execution must use the core capability
    orchestrator (/api/v1/capabilities/* via API), not this alias.
    """
    if not _verify_client_auth(request, x_supremeai_key):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: Invalid or missing X-SupremeAI-Key / Bearer token"
        )

    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict): raise HTTPException(status_code=400, detail="Invalid request body")

    capability = body.get("capability", "conversation.orchestrate")
    payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
    prompt = payload.get("prompt") or body.get("prompt") or ""
    conv_id = payload.get("conversation_id") or body.get("conversation_id")

    exec_id = f"exec-{uuid.uuid4().hex[:12]}"
    response_text = ""

    # Real capability execution (wiring): when the governed agent-tool surface
    # is on and CORE_API_URL is configured, relay this request to the core
    # capability orchestrator - the SSOT for capability policy (risk level,
    # tenant activation, approval). Core auth/policy decisions (401/403/404)
    # are mirrored, never bypassed: a capability core REJECTED must not fall
    # back into executing a chat completion. Only transport-level failure
    # (502/503) falls back to the honest chat passthrough below, which is
    # exactly the pre-wiring behavior when core is unreachable.
    relay_exc: HTTPException | None = None
    if _agent_tools_flag() and _core_api_base():
        try:
            core_result = await _forward_agent_request(
                "POST",
                "/api/v1/capabilities/execute",
                request,
                {"capability": capability, "source": "gateway", "payload": payload},
                timeout=15.0,
            )
        except HTTPException as exc:
            relay_exc = exc
        else:
            core_data = core_result.get("data")
            core_verification = core_result.get("verification") or {}
            return {
                "execution_id": core_result.get("execution_id") or exec_id,
                "status": core_result.get("status") or "completed",
                "capability": core_result.get("capability") or capability,
                "response": str((core_data or {}).get("response", ""))
                if isinstance(core_data, dict) else "",
                "data": {
                    "reasoning_steps": [],
                    "artifacts": [],
                    "mode": "core_capability_orchestrator",
                    "core_result": core_data if isinstance(core_data, dict) else None,
                },
                "verification": {
                    "verified": bool(core_verification.get("verified", False)),
                    "method": "core_capability_orchestrator",
                    "note": (
                        "Executed by the core capability orchestrator via the"
                        " governed agent-tool relay; core policy applied."
                    ),
                },
            }
        if relay_exc is not None and relay_exc.status_code in (401, 403, 404):
            raise relay_exc
        logger.warning(
            "Capability relay to core failed (%s); using chat passthrough",
            relay_exc.status_code if relay_exc else "unknown",
        )

    if prompt:
        chat_body = {
            "model": "auto",
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
        }
        if conv_id:
            chat_body["conversation_id"] = conv_id
        try:
            res = await _execute_chat_completion(request, chat_body, x_supremeai_key)
            if isinstance(res, JSONResponse):
                c_data = json.loads(res.body.decode("utf-8")) if hasattr(res, "body") else {}
                choices = c_data.get("choices") or []
                if choices and isinstance(choices[0], dict):
                    response_text = choices[0].get("message", {}).get("content", "")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"execute_capability completion fallback: {exc}")
            response_text = f"Capability {capability} executed."
    else:
        response_text = f"Capability {capability} executed."

    return {
        "execution_id": exec_id,
        "status": "completed",
        "capability": capability,
        "response": response_text or f"Capability {capability} acknowledged.",
        "data": {
            "reasoning_steps": [],
            "artifacts": [],
            # Honest-execution marker: this alias relays a chat completion; it
            # does not execute any capability, tool, or browser action.
            "mode": "chat_passthrough",
        },
        "verification": {
            # Previously always True with method "gateway_capability_router" —
            # the satellite control plane pinned that contract and shipped it.
            # Nothing was independently verified, so verified is now False.
            "verified": False,
            "method": "gateway_capability_passthrough",
            "note": "No capability executed — response is a passthrough chat completion.",
        }
    }


@app.post("/v1/ui/generate")
async def generate_ui_component(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key")
):
    """Specialized V0 / UI synthesis endpoint for SupremeAI Studio."""
    body = await authed_json_object(
        request, x_supremeai_key, invalid_json="Invalid JSON payload", not_object="Invalid request body"
    )

    msgs = body.get("messages") if not body.get("prompt") else None
    prompt = body.get("prompt") or (str(msgs[-1].get("content") or "") if isinstance(msgs, list) and msgs and isinstance(msgs[-1], dict) else "")
    ui_payload = {
        "model": os.getenv("V0_MODEL", "v0-1.0-md"),
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a master React Tailwind UI component synthesizer. "
                    "Generate complete, beautiful, production-ready React code without markdown chatter."
                ),
            },
            {"role": "user", "content": str(prompt)},
        ],
    }
    candidates = squad.get_candidate_slots("v0") if squad else []
    for provider, slot in candidates:
        status, resp = await forward_chat_completion(provider, slot.key, ui_payload, slot=slot)
        if 200 <= status < 300:
            return JSONResponse(status_code=status, content=resp)
    raise HTTPException(status_code=503, detail="Approved UI generation route unavailable")

# ── Admin router live-state + squad status/reload routes: moved to .admin_squad_routes (registered here, route order unchanged) ──
from .admin_squad_routes import router as _admin_squad_routes_router  # noqa: E402
from .admin_squad_routes import (  # noqa: E402,F401 — re-export for remaining app code and tests
    admin_router_live_state,
    admin_router_live_stream,
    admin_squad_reload,
    admin_squad_status,
)
app.include_router(_admin_squad_routes_router)


# ── Model-binding + relay-health admin routes (dashboard-editable key→model map) ──
# বাংলা: DB overlay (SQLite, TTL 5s) — admin dashboard থেকে "কোন API key-তে
# কোন model চলবে" বদলানো যায়, redeploy ছাড়াই। Binding কখনো route-approval
# প্রশস্ত করে না (সৎ-deny চুক্তি — model_binding_store.bound_models)। সাথে
# stealth relay quarantine-এর দেখা/পরিষ্কার (relay_health)।
from .model_binding_routes import router as _model_binding_routes_router  # noqa: E402
app.include_router(_model_binding_routes_router)


# ── Agent Tool Surface Proxy (audit item ⑯, 2026-11-24) ─────────────────────
# Chat tool-calling lives in CORE, not here: the governed registry, the MCP
# policy gate and the per-tenant allowlist are all core concerns, and this image
# must not import them (`.importlinter` contract `gateway-no-core-private`; the
# gateway image ships no `core/` tree at all — see PR #772's sibling audit note).
# The gateway therefore only *transports*: it forwards the manifest request and
# single tool calls to CORE_API_URL, and fails closed when that is unset. The
# loop itself never runs here, so nothing about tool governance is duplicated.


def _agent_tools_flag() -> bool:
    """Gateway-side view of the core flag — used for honest capability reporting."""
    return os.getenv("SUPREMEAI_AGENT_TOOLS", "").strip().lower() == "true"


def _agent_tools_enabled_for_chat() -> bool:
    """True only when chat tool-calling is genuinely reachable from this deployment.

    Both halves matter: the loop lives in core, so the flag alone is not enough
    (unset ``CORE_API_URL`` means the proxy 503s) and reachability alone is not
    enough (core would refuse with 403 when the flag is off).
    """
    return _agent_tools_flag() and bool(os.getenv("CORE_API_URL", "").strip())

# ── Agent tools, memory-graph and agent chat/stream proxy routes: moved to .agent_proxy_routes (registered here, route order unchanged) ──
from .agent_proxy_routes import router as _agent_proxy_routes_router  # noqa: E402
from .agent_proxy_routes import (  # noqa: E402,F401 — re-export for remaining app code and tests
    _forward_agent_stream,
    get_agent_tools,
    post_agent_chat,
    post_agent_stream,
    post_agent_tool_call,
    proxy_absorb_memory_passage,
    proxy_forget_memory_fact,
    proxy_get_memory_graph,
    proxy_memory_briefing,
    proxy_source_discovery,
    proxy_wipe_memory_graph,
)
app.include_router(_agent_proxy_routes_router)

# ── Conversation CRUD + message routes: moved to .conversation_routes (registered here, route order unchanged) ──
from .conversation_routes import router as _conversation_routes_router  # noqa: E402
from .conversation_routes import (  # noqa: E402,F401 — re-export for remaining app code and tests
    append_conversation_message,
    create_or_update_conversation,
    delete_conversation_endpoint,
    get_conversation_details,
    get_conversations,
    list_conversation_messages,
)
app.include_router(_conversation_routes_router)

# ── Workspace connections, execution mode and admin log routes: moved to .workspace_log_routes (registered here, route order unchanged) ──
from .workspace_log_routes import router as _workspace_log_routes_router  # noqa: E402
from .workspace_log_routes import (  # noqa: E402,F401 — re-export for remaining app code and tests
    detect_connection,
    get_admin_logs,
    get_my_workspace,
    register_connection,
    set_execution_mode,
    stream_admin_logs,
)
app.include_router(_workspace_log_routes_router)

# ── User preferences, latency telemetry, platform config and MCP tower routes: moved to .preference_routes (registered here, route order unchanged) ──
from .preference_routes import router as _preference_routes_router  # noqa: E402
from .preference_routes import (  # noqa: E402,F401 — re-export for remaining app code and tests
    get_latency_telemetry,
    get_mcp_tower_services,
    get_platform_config,
    get_preferences,
    hide_tool_card,
    restore_tool_card,
    update_preferences,
)
app.include_router(_preference_routes_router)

# ── Zero-cost code-to-image (/api/v1/media/code-to-image): #3191-ফলো-আপ — core-র চুক্তি-টুইন এখানেও ──
# বাংলা: mirror-এর /api/media/code-to-image relay SUPREMEAI_CORE_URL (এই gateway)-এ আসে;
# core-অ্যাপ আলাদা করে deploy না-থাকায় gateway-ই visual_gen লেনটি (ইমেজে ship-করা core/
# থেকে) serve করে — চুক্তি apps/core/api/routes/media.py-র হুবহু।
from .media_routes import router as _media_routes_router  # noqa: E402
from .media_routes import code_to_image  # noqa: E402,F401 — re-export for tests
app.include_router(_media_routes_router)

