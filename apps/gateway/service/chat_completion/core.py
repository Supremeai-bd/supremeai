"""core slice of gateway.service.chat_completion — moved verbatim (E1 split, #2081)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any, Optional

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import _seam, trivial_reply
from .fallback_errors import (
    build_vision_text_fallback_body,
    extract_choice_text,
    extract_image_fallback_text,
    format_nonstream_fallback_detail,
    format_stream_failure_error,
    persist_assistant_reply,
    sanitize_response_payload,
)
from .routing import (
    RELAY_MIN_TIMEOUT_S,
    _api_fallback_enabled,
    _connect_timeout_for,
    _first_token_timeout_for,
    _route_deadline_for,
    _spark_prefers_gemini,
    _vision_connect_s,
    _vision_first_token_s,
    _vision_route_deadline_s,
)
from .streaming import (
    CHAT_STREAM_HEARTBEAT_CEILING_S,
    _aiter_stream_first_token,
    _safe_stream_error,
)

logger = logging.getLogger("supremeai.gateway")

async def _execute_chat_completion(
    request: Request,
    body: dict,
    x_supremeai_key: Optional[str] = None
):
    """Core completion execution engine for /v1/chat/completions and compatibility aliases."""
    if not isinstance(body, dict): raise HTTPException(status_code=400, detail="Invalid request body: JSON object expected")
    # Per-request latency attribution (see gateway/service/request_trace.py).
    trace = _seam('RequestTrace')(model=str(body.get("model") or "supreme-spark"))
    if not _seam('_verify_client_auth')(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized: Invalid or missing X-SupremeAI-Key / Bearer token")
    trace.mark("auth")

    # ── Typed client key: model-set enforcement (#2596 E2 honest deny) ────────
    # বাংলা: key_type-যুক্ত key শুধু তার type-এর model তালিকার বাইরের virtual
    # model চাইলে সৎ 403 — কোনো fake completion নয়, নীরব downgrade-ও নয়।
    # Untyped key/session/guest আগের মতোই pass-through (pass-through-ই default)।
    # (এই মডিউল service/chat_completion/ সাব-প্যাকেজ — sibling import এক হপ উপরে।)
    try:
        from ..key_type_policy import enforce_model_permission
    except ImportError:  # pragma: no cover — flat deploy layout (service/ on sys.path)
        from service.key_type_policy import enforce_model_permission  # type: ignore[no-redef]
    enforce_model_permission(request, body)

    # Cost guard: throttle ONLY guest-class requests (keyed auth is never limited).
    # Classification here is a cost-guard signal, NOT an auth decision: client
    # headers are spoofable but harmless here (worst case = over-throttle).
    if _seam('_is_guest_cost_guard_signal')(request, _seam('_extract_token')(request, x_supremeai_key)):
        allowed, retry_after = _seam('_guest_rate_limit')(request)
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Guest rate limit exceeded ({_seam('GUEST_RATE_LIMIT_PER_MIN')}/min per IP). "
                    "Attach an X-SupremeAI-Key for unrestricted access."
                ),
                headers={"Retry-After": str(int(retry_after) + 1)},
            )

    # ── Attachments (vision Q&A + document grounding) ────────────────────────
    # বাংলা: frontend contract-এর message-level attachment/attachments এখানে
    # সংগ্রহ হয় — ছবি vision content-part হিসেবে মেসেজে ঢোকে (বিদ্যমান gemini
    # vision lane), ডকুমেন্ট-টেক্সট + সৎ ব্যর্থতা-নোটিশ context compiler-এর
    # untrusted block-এ যায়। কোনো attachment সাইলেন্টলি হারায় না (CAPABILITY_
    # REALITY_MATRIX §3.10 closure; guards: gateway/tests/test_chat_attachments.py)।
    # Tool-loop iteration-এ (._tool_iteration) পুনরায় সংগ্রহ/ইনজেকশন বন্ধ —
    # ছবি-পার্ট দুইবার ঢুকবে না।
    is_tool_iteration = bool(body.get("_tool_iteration"))
    if is_tool_iteration:
        attachment_batch = _seam('collect_attachments')([])
    else:
        attachment_batch = _seam('collect_attachments')(body.get("messages") or [])
        if attachment_batch.rejected:
            raise HTTPException(status_code=400, detail=attachment_batch.rejected)
        if attachment_batch.image_parts:
            _seam('inject_image_parts')(body.get("messages") or [], attachment_batch.image_parts)

    # ── Trivial-input fast-path ─────────────────────────────────────────────
    # A greeting needs no memory write, no identity anchor and no model. Before
    # this, "hi" paid for two SQLite commits, a ~776-token context compile, a
    # squad route decision and an upstream call. Answering it here costs a regex
    # and is the single highest-ratio latency change for that class of request.
    # Closed-set matching only (see trivial_input.py); anything ambiguous falls
    # through to the real pipeline, because a wrong fast answer is worse than a
    # slow correct one.
    try:
        # Default-OFF outside production. This intercepts before any upstream
        # call, so it is exactly the kind of behaviour a self-hosted or test
        # deployment must be able to keep deterministic ("Hello" to a fixture
        # model must reach that model). Production opts in by default because it
        # is the deployment the 6.2s complaint came from.
        _trivial_on = os.getenv(
            "SUPREMEAI_TRIVIAL_FASTPATH",
            "1" if os.getenv("ENVIRONMENT", "").strip().lower() == "production" else "0",
        ).strip().lower() in ("1", "true", "yes", "on")
        # Stateful and streaming requests must use the normal ownership,
        # persistence and response-protocol path.
        _stateful = (body.get("conversation_id") or body.get("session_id")
                     or request.headers.get("x-conversation-id")
                     or request.headers.get("x-session-id"))
        _trivial = (
            trivial_reply(body)
            if _trivial_on
            and not _stateful
            and not body.get("stream")
            and not attachment_batch.had_attachments
            and not is_tool_iteration
            else None
        )
    except Exception:
        _trivial = None
    if _trivial is not None:
        _trivial["created"] = int(time.time())
        trace.mark("upstream")  # nothing was sent upstream; keeps the trace honest
        trace.lane = "trivial"
        trace.provider = "template"
        trace.log()
        return JSONResponse(
            status_code=200,
            content=_trivial,
            headers={
                "X-SupremeAI-Provider": "trivial-template",
                "X-SupremeAI-Tier": "zero-cost",
                "Server-Timing": trace.server_timing(),
            },
        )

    from .route_arbiter import API_ONLY_MODELS, RELAY_ONLY_MODELS, route_arbiter

    requested_model = body.get("model") or "supreme-spark"
    if not isinstance(requested_model, str):
        raise HTTPException(status_code=400, detail="model must be a string")
    requested_model = requested_model.strip() or "supreme-spark"
    model_alias = requested_model.lower()
    relay_only = model_alias in RELAY_ONLY_MODELS
    if relay_only and not _seam('STEALTH_WEBHOOK_URL') and not _api_fallback_enabled():
        raise HTTPException(status_code=503, detail="Stealth Webhook relay is currently unconfigured")
    preferred_provider = None

    has_image = _seam('has_image_input')(body)
    if has_image:
        if relay_only:
            raise HTTPException(status_code=503, detail="Vision input is unavailable on the webhook-only route")
        preferred_provider = "gemini"
    elif relay_only:
        preferred_provider = "ghost_gemini"
    elif model_alias in API_ONLY_MODELS:
        preferred_provider = "auto"
    elif model_alias.startswith("supremeai/"):
        preferred_provider = model_alias.split("/", 1)[1]
    elif model_alias in ("supreme-spark", "supremeai-spark", "supremeai-fast"):
        # বাংলা মন্তব্য (quality-guard): বাংলা-প্রধান fast-lane request প্রথমে
        # Gemini — লুপ-প্রবণ 8B মডেল আগে না পেয়ে quality নিশ্চিত; groq
        # cascade fallback-এ অক্ষত।
        preferred_provider = (
            "gemini"
            if _spark_prefers_gemini(body.get("messages"), body.get("language_pref") or body.get("language"))
            else "groq"
        )
    elif model_alias in ("supreme-reason", "supremeai-reasoning"):
        preferred_provider = "gemini"
    elif model_alias in _seam('PROVIDER_CONFIGS'):
        preferred_provider = model_alias

    # Normalize multimodal/structured content blocks (e.g. from Kilo Code/Roo Code/Cursor)
    # into clean strings so downstream schemas and relays never fail with 422.
    if not has_image and isinstance(body.get("messages"), list):
        for msg in body["messages"]:
            if isinstance(msg, dict):
                c = msg.get("content")
                if isinstance(c, list):
                    msg["content"] = "\n".join(
                        part.get("text", "") if isinstance(part, dict) else str(part)
                        for part in c
                        if (isinstance(part, dict) and part.get("text")) or not isinstance(part, dict)
                    )

    # Conversation-ID carry-over & persistence
    conv_id = (
        body.get("conversation_id")
        or body.get("session_id")
        or request.headers.get("x-conversation-id")
        or request.headers.get("x-session-id")
    )
    try:
        user_id = _seam('_extract_user_id')(request)
    except HTTPException as exc:
        if exc.status_code != 401 or conv_id:
            raise
        # An API credential may authorize stateless chat without identifying
        # an end user. Never read or write shared anonymous memory.
        user_id = None
    incoming_msgs = body.get("messages", [])
    # বাংলা: content এখন parts-list হতে পারে (ছবি-অ্যাটাচমেন্ট) — শুধু টেক্সট
    # অংশ persistence/ভাষা-শনাক্তকরণে যাবে, ছবি-পার্ট কখনো str() repr নয়।
    last_user_msg = next((_seam('content_text')(m.get("content")) for m in reversed(incoming_msgs) if isinstance(m, dict) and m.get("role") == "user"), None)

    # 1. Message persistence (Canonical 3-tier memory store & legacy storage)
    # বাংলা: tool-loop iteration-এ persistence বন্ধ — বাইরের কল ইউজার-বার্তাটি
    # একবারই জমা রাখে; প্রতি round-trip-এ ডুপ্লিকেট হবে না।
    persisted_message_id = None
    if conv_id and last_user_msg and not is_tool_iteration:
        # বাংলা মন্তব্য: মালিকানা যাচাই ব্যর্থ হলে কোনো inference বা মেমোরি mutation নয়।
        if not _seam('append_canonical_message'):
            raise HTTPException(status_code=503, detail="Conversation storage unavailable")
        try:
            persisted_message = await asyncio.to_thread(_seam('append_canonical_message'), conv_id, "user", str(last_user_msg), user_id=user_id)
            if isinstance(persisted_message, dict):
                persisted_message_id = persisted_message.get("id")
        except PermissionError:
            raise HTTPException(status_code=403, detail="Conversation access denied")
        except Exception as exc:
            logger.warning("Canonical memory store error (user msg): %s", exc)
            raise HTTPException(status_code=503, detail="Conversation storage unavailable")
        if _seam('add_message'):
            try:
                await asyncio.to_thread(_seam('add_message'), conv_id, "user", str(last_user_msg), user_id=user_id)
            except PermissionError:
                raise HTTPException(status_code=403, detail="Conversation access denied")
            except Exception as exc:
                logger.warning("Legacy conversation storage error (%s)", type(exc).__name__)
                raise HTTPException(status_code=503, detail="Conversation storage unavailable")

    # Persistent preferences are an explicit opt-in for verified registered users.
    # Guest and generic service keys cannot create a cross-session user profile.
    try:
        registered_user_id = _seam('_extract_registered_user_id')(request)
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        registered_user_id = None
    if (not is_tool_iteration and registered_user_id and isinstance(incoming_msgs, list) and incoming_msgs
            and isinstance(incoming_msgs[-1], dict) and incoming_msgs[-1].get("role") == "user"
            and isinstance(incoming_msgs[-1].get("content"), str)):
        if not _seam('ingest_consented_personal_memory'):
            raise HTTPException(status_code=503, detail="Personal memory storage unavailable")
        try:
            await asyncio.to_thread(_seam('ingest_consented_personal_memory'), registered_user_id, incoming_msgs)
        except Exception as exc:
            logger.warning("Personal memory operation failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=503, detail="Personal memory storage unavailable")

    trace.mark("persist")

    # ── Server-side tool loop (CAPABILITY_REALITY_MATRIX §4.1; guards: test_chat_tool_loop.py)
    # বাংলা: execute_tools (tools ঐচ্ছিক) বা auto-mode-এ গভীর জ্ঞান-প্রশ্নে মডেল নিজেই web_search/open_url চালায়।
    if not is_tool_iteration and _seam('should_run_tool_loop')(body):
        if not body.get("tools"):  # wiring fix (#teach): schema না থাকলে রেজিস্ট্রি থেকে
            body["tools"] = _seam('openai_tool_schemas')()
        return await _seam('_run_server_tool_loop')(request, body, x_supremeai_key)

    # 2. Server-Side Context Compiler (Phase 1):
    # Injects Core Identity Anchor + Platform Grounding Sheet + 3-Tier Memory + Deterministic Sampling Lock
    if not _seam('compile_chat_context'):
        raise HTTPException(status_code=503, detail="Chat context unavailable")
    if _seam('compile_chat_context'):
        try:
            if _seam('resolve_sampling_knobs'):
                knobs = _seam('resolve_sampling_knobs')(
                    messages=body.get("messages", []),
                    mode=body.get("mode") or requested_model,
                    max_tokens=body.get("max_tokens", 4096),
                )
                for k, v in knobs.items():
                    if k not in body or body[k] is None:
                        body[k] = v

            # Web grounding (issue #970) + URL open (user-shared links) both
            # feed untrusted context blocks. They are independent fetches, so
            # they run CONCURRENTLY (see _fetch_untrusted_web_contexts); each
            # task fails open on its own - any problem means "no block".
            # বাংলা: tool-loop iteration-এ fetch বাদ — ফল history-তে আছে।
            if is_tool_iteration:
                web_context, url_context = None, None
            else:
                web_context, url_context = await _seam('_fetch_untrusted_web_contexts')(
                    body.get("messages", []), _seam('fetch_web_context'), _seam('fetch_url_context')
                )

            raw_si = body.get("semantic_intent")
            body["messages"] = await asyncio.to_thread(
                _seam('compile_chat_context'),
                messages=body.get("messages", []), conversation_id=conv_id, user_id=user_id,
                language_pref=body.get("language_pref") or body.get("language") or "auto",
                response_style=body.get("response_style", "balanced"), persisted_message_id=persisted_message_id,
                web_context=web_context, url_context=url_context,
                doc_context=attachment_batch.doc_blocks + attachment_batch.notices,
                semantic_intent=raw_si if isinstance(raw_si, dict) else None,
                brain_planner_mode=body.get("brain_planner_mode"),
            )
        except Exception as exc:
            logger.warning("Context compiler error: %s", exc)
            raise HTTPException(status_code=503, detail="Chat context unavailable")

    def _format_sse_chunk(chunk_id: str, m_name: str, delta_text: str, is_final: bool, branding: Any) -> dict[str, Any]:
        p = {
            "id": chunk_id or "chatcmpl-stream",
            "object": "chat.completion.chunk",
            "created": int(time.time()),
            "model": m_name,
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": delta_text},
                    "finish_reason": "stop" if is_final else None,
                }
            ],
            "supremeai": branding,
        }
        if conv_id:
            p["conversation_id"] = conv_id
            p["session_id"] = conv_id
        return p

    # বাংলা: কেবল client-এর explicit source_search অনুরোধে governed core-এ যাই।
    # Consent ও query মডেল নয়, caller পাঠায়; অন্য কোনো chat স্বয়ংক্রিয়ভাবে যায় না।
    if "source_search" in body:
        from .source_discovery_chat import is_bengali_request, render_discovery
        spec = body.get("source_search")
        if not isinstance(spec, dict):
            raise HTTPException(status_code=400, detail="Invalid source search request")
        if not _seam('validate_and_sanitize'):
            raise HTTPException(status_code=503, detail="Response sanitizer unavailable")
        source_result = await _seam('_forward_agent_request')("POST", "/api/research/source-search", request, spec, timeout=12.0)
        try:
            content = render_discovery(source_result, bengali=is_bengali_request(last_user_msg, body.get("language_pref") or body.get("language")))
        except ValueError as exc:
            logger.warning("Invalid source discovery result (%s)", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Invalid source discovery response") from exc
        try:
            sanitized = _seam('validate_and_sanitize')({"choices": [{"message": {"role": "assistant", "content": content}}]})
            content = sanitized["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("Invalid sanitized response")
        except Exception as exc:
            logger.warning("Source discovery response rejected (%s)", type(exc).__name__)
            raise HTTPException(status_code=500, detail="Response rejected") from exc
        if conv_id:
            try:
                if not _seam('append_canonical_message'):
                    raise RuntimeError("Conversation storage unavailable")
                await asyncio.to_thread(_seam('append_canonical_message'), conv_id, "assistant", content, user_id=user_id,
                                        provider="source-discovery", model=requested_model,
                                        metadata={"source_search": True})
                if _seam('add_message'):
                    await asyncio.to_thread(_seam('add_message'), conv_id, "assistant", content, user_id=user_id)
            except Exception as exc:
                logger.warning("Source discovery conversation storage failed (%s)", type(exc).__name__)
                raise HTTPException(status_code=503, detail="Conversation storage unavailable") from exc
        brand = {"channel": "a", "engine": "source", "tier": "unknown", "label": "SupremeAI · source discovery"}
        chunk_id = f"chatcmpl-search-{int(time.time() * 1000)}"
        trace.mark("upstream")
        trace.lane, trace.provider = "source-discovery", "governed-sources"
        trace.log()
        headers = {"Server-Timing": trace.server_timing(), "Cache-Control": "no-store"}
        if body.get("stream"):
            async def stream_source_result():
                yield f"data: {json.dumps(_format_sse_chunk(chunk_id, requested_model, content, False, brand))}\n\n"
                yield f"data: {json.dumps(_format_sse_chunk(chunk_id, requested_model, '', True, brand))}\n\n"
                yield "data: [DONE]\n\n"
            return StreamingResponse(stream_source_result(), media_type="text/event-stream", headers=headers)
        response = {"id": chunk_id, "object": "chat.completion", "created": int(time.time()),
                    "model": requested_model, "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
                    "supremeai": brand, "source_search": {"status": source_result.get("status"), "executed": source_result.get("executed")}}
        if conv_id:
            response.update({"conversation_id": conv_id, "session_id": conv_id})
        return JSONResponse(status_code=200, content=response, headers=headers)

    # Do not share private completions or bypass current lane/approval checks
    # through the legacy prompt-only cache namespace.
    trace.mark("context")

    route_arbiter.squad = _seam('squad')
    decision = route_arbiter.choose_best_route(
        requested_model=requested_model,
        preferred_provider=preferred_provider,
        adaptive_routes=_seam('_adaptive_routes'),
        stealth_available=bool(_seam('STEALTH_WEBHOOK_URL')),
        has_image=has_image,
    )
    use_priority_1 = decision.route_type == "stealth-webhook"
    candidates = decision.candidate_slots or []
    router_mode = os.getenv("ROUTER_MODE", "soft").strip().lower()
    if router_mode == "hard" and preferred_provider:
        candidates = [c for c in candidates if c[0] == preferred_provider] or candidates
    if not candidates and not use_priority_1:
        # বাংলা (plan 0.3): vision candidate শূন্য (vision key নেই) কিন্তু
        # OCR টেক্সট থাকলে text-mode fallback-এর জন্য টেক্সট candidate নাও —
        # নইলে আগের সৎ 503। _vision_fallback_body নিচে (lane ঘোষণার পর)
        # তৈরি হয়; এখানে শুধু টেক্সটের উপস্থিতি চেয়ে candidate ভরো।
        if has_image and _seam('squad'):
            try:
                _early_image_text = extract_image_fallback_text(body, attachment_batch)
            except Exception:
                logger.debug("Vision fallback early text extraction failed", exc_info=True)
                _early_image_text = ""
            if _early_image_text:
                candidates = _seam('squad').get_candidate_slots("auto", vision=False)
        if not candidates:
            reason = "Vision analysis is temporarily unavailable" if has_image else "No approved free API route available"
            raise HTTPException(status_code=503, detail=reason)

    # Lane is known here; record it before any upstream call so a timeout still
    # tells us WHICH lane timed out.
    trace.mark("route")
    trace.lane = decision.route_type
    trace.provider = preferred_provider or (candidates[0][0] if candidates else None)

    # বাংলা (honesty contract): relay ব্যর্থ হলে তার নির্দিষ্ট কারণ শেষ
    # fallback বার্তায় বহন করা হয় — জেনেরিক "all unavailable" লাইনে root
    # cause মুছে যায় না (client/operator দুজনেই আসল কারণ দেখবে)।
    _relay_failure_detail: str | None = None
    # বাংলা (#1129 B): non-stream failover-এর tried provider + 429 পর্যবেক্ষণ —
    # চূড়ান্ত fallback detail-এ সৎভাবে যায় (সব ব্যর্থ হলেই)।
    _ns_tried_providers: list = []
    _ns_saw_429 = False

    # বাংলা (plan 0.3 — vision text fallback): সব vision candidate ব্যর্থ
    # হলে সৎ 502-এর বদলে ক্লায়েন্ট-OCR/server-extracted টেক্সট দিয়ে
    # text-mode উত্তর চেষ্টা হবে (brand-এ "degraded" লেবেলসহ)। টেক্সটই
    # না পেলে আচরণ আগের মতোই — 502। ভুয়া OCR কখনো বানানো হয় না।
    _vision_fallback_body: dict | None = None
    _vision_fallback_tried = False
    if has_image:
        try:
            _image_text = extract_image_fallback_text(body, attachment_batch)
        except Exception:
            logger.debug("Vision fallback text extraction failed", exc_info=True)
            _image_text = ""
        if _image_text:
            _vision_fallback_body = build_vision_text_fallback_body(body, _image_text)

    if use_priority_1:
        w_status, w_response = None, None
        start_time = time.time()
        try:
            # The relay is the lane a slow 6.2s reply actually came from: its
            # timeout was a flat 8s regardless of the model's declared budget.
            relay_timeout_s = min(
                _seam('STEALTH_WEBHOOK_TIMEOUT'),
                max(_route_deadline_for(requested_model), RELAY_MIN_TIMEOUT_S),
            )
            w_status, w_response = await _seam('forward_stealth_webhook')(
                _seam('STEALTH_WEBHOOK_URL'),
                _seam('STEALTH_WEBHOOK_SECRET'),
                body,
                timeout=relay_timeout_s,
            )
        except Exception as exc:
            logger.warning(f"Priority-1 Web Relay attempt exception: {exc}")
            w_status, w_response = 500, None

        # Auto-wrap raw {"reply": "..."} payloads if received
        # বাংলা মন্তব্য: কাঁচা {"reply": ...} পে-লোডে যদি source বা engine থাকে, তা নতুন ডিকশনারিতে প্রিজার্ভ করি যেন ব্র্যান্ডিং ব্যাজ w.xx না হয়ে আসল ইঞ্জিন দেখায়।
        if isinstance(w_response, dict) and "reply" in w_response and "choices" not in w_response and str(w_response["reply"]).strip():
            raw_engine = w_response.get("supremeai_engine") or w_response.get("engine") or w_response.get("source")
            w_response = {
                "id": "chatcmpl-stealth-" + os.urandom(6).hex(),
                "object": "chat.completion",
                "created": int(time.time()),
                "model": body.get("model", "auto"),
                "supremeai_engine": raw_engine,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": str(w_response["reply"]).strip(),
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            }

        chat_content = ""
        if (
            isinstance(w_response, dict)
            and bool(w_response.get("choices"))
            and isinstance(w_response["choices"], list)
            and len(w_response["choices"]) > 0
            and isinstance(w_response["choices"][0], dict)
            and isinstance(w_response["choices"][0].get("message"), dict)
        ):
            chat_content = str(w_response["choices"][0]["message"].get("content", "")).strip()

        # SPINE-style stream sanitization: strip unearned cushions / reflexive
        # apologies from the relay output before serving (no mid-stream pivot
        # here because the full content is already buffered).
        if chat_content:
            try:
                from gateway.service.stream_sanitizer import (
                    sanitize_stream as _sanitize_stream,
                )
            except ImportError:
                try:
                    from service.stream_sanitizer import (
                        sanitize_stream as _sanitize_stream,
                    )
                except ImportError:
                    _sanitize_stream = None
            if _sanitize_stream is not None:
                chat_content = _sanitize_stream(chat_content).text

        # বাংলা মন্তব্য (quality-guard): relay-এর full-buffered reply-তেও
        # repetition loop আসতে পারে। লুপ পেলে এটিকে invalid ধরি — নিচের
        # ব্যর্থতা-পথ তখন adaptive failover-এ চলে যায় (relay-only হলে
        # fail-closed 502)। আবর্জনা কখনো brand/persist/stream হয় না।
        if chat_content and _seam('is_degenerate_repetition') and _seam('is_degenerate_repetition')(chat_content):
            logger.warning("Stealth relay reply rejected: degenerate repetition loop")
            chat_content = ""

        # Reject mock/dummy stubs and require genuine non-empty content
        is_valid_chat = bool(chat_content) and not any(
            marker in chat_content for marker in ("Web Session Active", "health=", "Authenticated via")
        )

        # 3. Post-Generation Response Guard (Phase 2): Identity Bleed Scrubbing & Stub/Markdown Sanitization
        if is_valid_chat and _seam('validate_and_sanitize') is None:
            raise HTTPException(status_code=503, detail="Response sanitization unavailable")
        if is_valid_chat:
            try:
                w_response = _seam('validate_and_sanitize')(w_response)
                if (
                    isinstance(w_response, dict)
                    and w_response.get("choices")
                    and isinstance(w_response["choices"][0].get("message"), dict)
                ):
                    chat_content = str(w_response["choices"][0]["message"].get("content", "")).strip()
            except Exception as exc:
                logger.warning(f"Response guard rejected output: {exc}")
                is_valid_chat = False

        # 4. Provider Attempts Ledger (Phase 3 persistence)
        if _seam('log_provider_attempt'):
            try:
                latency_ms = int((time.time() - start_time) * 1000)
                _seam('log_provider_attempt')(
                    request_id=f"req-{uuid.uuid4().hex[:10]}",
                    conversation_id=conv_id or "ephemeral",
                    provider="stealth-webhook",
                    model=body.get("model", "auto"),
                    status_code=w_status or 500,
                    latency_ms=latency_ms,
                    error_message=None if is_valid_chat else "Invalid chat or stub content rejected by guard",
                )
            except Exception as exc:
                logger.debug(f"Failed to log provider attempt: {exc}")

        if w_status is not None and 200 <= w_status < 300 and is_valid_chat:
            _seam('_adaptive_routes')["stealth-webhook"].record(
                (time.time() - start_time) * 1000,
                success=True,
                remaining=(w_response.get("remaining") if isinstance(w_response, dict) else None),
            )
            # Server-decided reply badge (e.g. "SupremeAI w.ge Turbo"); UI only displays it.
            served_model = str(w_response.get("model") or "")
            engine_src = w_response.get("supremeai_engine") or (
                served_model if served_model and served_model != "auto" else "gemini"
            )
            w_response["supremeai"] = _seam('build_brand')("w", str(engine_src), served_model)
            headers = {
                "X-SupremeAI-Provider": "stealth-webhook",
                "X-SupremeAI-Slot": "adaptive-route",
                "X-SupremeAI-Tier": "free-tier-adaptive",
            }

            if conv_id:
                w_response["conversation_id"] = conv_id
                w_response["session_id"] = conv_id
                if chat_content:
                    if _seam('append_canonical_message'):
                        try:
                            await asyncio.to_thread(
                                _seam('append_canonical_message'),
                                conv_id,
                                "assistant",
                                chat_content,
                                user_id=user_id,
                                provider="stealth-webhook",
                                model=served_model or "auto",
                                metadata={"supremeai": w_response.get("supremeai")},
                            )
                        except Exception as exc:
                            logger.warning("Canonical memory store error (assistant msg): %s", type(exc).__name__)
                            raise HTTPException(status_code=503, detail="Conversation storage unavailable") from exc
                    else:
                        raise HTTPException(status_code=503, detail="Conversation storage unavailable")
                    if _seam('add_message'):
                        try:
                            await asyncio.to_thread(
                                _seam('add_message'),
                                conv_id,
                                "assistant",
                                chat_content,
                                extra={"supremeai": w_response.get("supremeai")},
                                user_id=user_id,
                            )
                        except Exception as exc:
                            logger.warning("Legacy storage error (assistant msg): %s", type(exc).__name__)
                            raise HTTPException(status_code=503, detail="Conversation storage unavailable") from exc

            if body.get("stream"):
                async def stream_generator():
                    # Stream tokens in progressive chunks
                    words = chat_content.split(" ")
                    for idx, word in enumerate(words):
                        chunk_text = word + (" " if idx < len(words) - 1 else "")
                        chunk_payload = _format_sse_chunk(
                            w_response.get("id"), served_model, chunk_text, idx == len(words) - 1, w_response.get("supremeai")
                        )
                        yield f"data: {json.dumps(chunk_payload)}\n\n"
                        await asyncio.sleep(0.012)
                    yield "data: [DONE]\n\n"

                return StreamingResponse(
                    stream_generator(),
                    media_type="text/event-stream",
                    headers={**headers, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                )

            trace.mark("upstream")
            trace.provider = engine_src
            trace.log()
            headers["Server-Timing"] = trace.server_timing()
            return JSONResponse(status_code=w_status, content=w_response, headers=headers)

        _seam('_adaptive_routes')["stealth-webhook"].record(
            (time.time() - start_time) * 1000,
            success=False,
        )
        logger.warning("Stealth Webhook relay failed or returned no chat reply (status=%s)", w_status)
        _relay_failure_detail = (
            str((w_response or {}).get("error") or f"relay returned status {w_status}")
            if isinstance(w_response, dict)
            else f"relay returned status {w_status}"
        )
        if relay_only:
            if _api_fallback_enabled() and _seam('squad'):
                # Admin-enabled fallback: serve from the sovereign API pool
                # instead of hard-failing. Default (false) preserves the
                # documented relay-only lock.
                logger.warning(
                    "ENABLE_API_FALLBACK=true: relay unavailable for %s; "
                    "falling through to API pool.",
                    requested_model,
                )
                candidates = _seam('squad').get_candidate_slots("auto", vision=has_image)
                use_priority_1 = False
            else:
                raise HTTPException(status_code=502, detail="Stealth Webhook relay is unavailable")

    if _seam('squad') and candidates:
        # Audit P0-5 fix: TRUE streaming. When the client asks for SSE, live-
        # proxy upstream chunks via stream_chat_completion_events (internal
        # model cascade included) instead of buffering the whole reply and
        # re-simulating it word-by-word with asyncio.sleep(0.01).
        # Multi-provider failover: if candidate 0 fails before producing any tokens,
        # seamlessly fail over to candidate 1..N in the squad.
        if body.get("stream") and candidates:
            stream_served_model = requested_model or "supremeai-api"
            stream_chunk_id = f"chatcmpl-stream-{int(time.time() * 1000)}"

            # বাংলা মন্তব্য (quality-guard): প্রথম yield-এর আগে এই অক্ষর-সংখ্যক
            # টেক্সট বাফার করে quality gate চালানো হয়। Groq-স্তরের গতিতে এটি
            # ~0.2s বিলম্ব — এর বিনিময়ে repetition loop-দানকারী candidate একটি
            # ফ্রেমও ইউজারের কাছে পৌঁছানোর আগেই বাদ পড়ে।
            _STREAM_QUALITY_GATE_CHARS = 200

            async def squad_true_stream_generator():
                acc: list = []
                pending: list = []  # pre-emit quality-gate buffer (প্রথম yield-এর আগে)
                started, completed, saw_tool_calls = False, False, False
                tail_n, stream_tail = (_seam('DEGENERATE_STREAM_TAIL_CHARS') or 600), ""  # বাংলা মন্তব্য: O(n·tail_n) রোলিং টেইল বাফার
                last_stream_err = "Upstream stream failed"
                # বাংলা (#1129 B): প্রথম specific quota কারণ ধরে রাখা (শেষ generic
                # error-এ হারায় না) + try-করা provider তালিকা চূড়ান্ত বার্তায়।
                stream_quota_err: str | None = None
                stream_tried_providers: list = []
                last_brand = _seam('build_brand')("api", candidates[0][0], stream_served_model)
                # বাংলা মন্তব্য: per-model budget (route_arbiter-এর ঘোষিত threshold),
                # flat global envelope নয়: supreme-spark 1.5s promise-এ 8s খরচ করতে
                # পারে না। vision হলে আলাদা multimodal budget (ছবি আপলোড + VLM
                # first-token কখনো text envelope-এ আসে না — root-cause fix)।
                stream_deadline_s = (
                    _vision_route_deadline_s() if has_image else _route_deadline_for(requested_model)
                )
                stream_connect_s = (
                    _vision_connect_s() if has_image else _connect_timeout_for(requested_model)
                )
                stream_first_token_s = (
                    _vision_first_token_s() if has_image else _first_token_timeout_for(requested_model)
                )
                route_deadline = time.monotonic() + stream_deadline_s

                for provider, slot in candidates:
                    if not started and time.monotonic() > route_deadline:
                        logger.warning(
                            "[stream] Route deadline (%.1fs, budget for %s) exceeded before first token; stopping failover.",
                            stream_deadline_s,
                            requested_model,
                        )
                        break
                    slot.total_calls += 1
                    call_start = time.monotonic()
                    if provider not in stream_tried_providers:
                        stream_tried_providers.append(provider)
                    stream_brand = _seam('build_brand')("api", provider, stream_served_model)
                    last_brand = stream_brand

                    header_at: float | None = None
                    upstream_produced = False  # বাংলা মন্তব্য: first-token metrics প্রতি candidate-এ একবারই।
                    stream_iter = _seam('stream_chat_completion_events')(
                        provider,
                        slot.key,
                        body,
                        slot=slot,
                        deadline_s=max(0.001, route_deadline - time.monotonic()),
                    ).__aiter__()
                    try:
                        async for kind, data in _aiter_stream_first_token(
                            stream_iter,
                            connect_timeout_s=stream_connect_s,
                            first_token_timeout_s=stream_first_token_s,
                            route_deadline=route_deadline,
                            heartbeat_ceiling_s=CHAT_STREAM_HEARTBEAT_CEILING_S,
                        ):
                            if kind == "status":
                                header_at = time.monotonic()
                                continue
                            if kind == "done":
                                # বাংলা মন্তব্য (quality-guard): ছোট reply পুরোটাই
                                # pre-emit buffer-এ শেষ হতে পারে — commit-এর আগে
                                # ফাইনাল gate চালাই; লুপ হলে পরের candidate-এ যাই।
                                joined = "".join(pending)
                                if joined and _seam('is_degenerate_repetition') and _seam('is_degenerate_repetition')(joined):
                                    call_latency = (time.monotonic() - call_start) * 1000
                                    pool = _seam('squad').pools.get(provider) if _seam('squad') else None
                                    if pool:
                                        pool.report_injury(slot, 502, call_latency)
                                    _seam('_adaptive_routes')["api-pool"].record(call_latency, success=False)
                                    logger.warning(
                                        "[stream] Provider %s slot %s emitted a degenerate repetition loop before commit; failing over.",
                                        provider,
                                        slot.name,
                                    )
                                    acc.clear()
                                    pending.clear()
                                    break
                                if pending:
                                    started = True
                                    for chunk_text in pending:
                                        yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                                    pending.clear()
                                # The first delta commits the provider, not the result.
                                completed = started
                                break
                            if kind == "event":
                                tool_calls = data.get("tool_calls")
                                text = data.get("delta") or ""
                                if not upstream_produced and (text or tool_calls):
                                    upstream_produced = True
                                    first_token_ms = (time.monotonic() - call_start) * 1000
                                    header_ms = (header_at - call_start) * 1000 if header_at is not None else -1.0
                                    if _seam('squad'):
                                        _seam('squad').report_success(provider, slot, first_token_ms, first_token_ms=first_token_ms)
                                    _seam('_adaptive_routes')["api-pool"].record(first_token_ms, success=True)
                                    logger.info(
                                        "[stream] first token provider=%s slot=%s model=%s header_ms=%.0f first_token_ms=%.0f",
                                        provider,
                                        slot.name,
                                        body.get("model"),
                                        header_ms,
                                        first_token_ms,
                                    )
                                if tool_calls:
                                    saw_tool_calls = True
                                    if pending:
                                        for chunk_text in pending:
                                            yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                                        pending.clear()
                                    # বাংলা মন্তব্য: tool delta সঙ্গে সঙ্গে ইউজারের কাছে যায় —
                                    # প্রথম delta-ই provider-কে commit করে (আগের চুক্তি)।
                                    started = True
                                    chunk_payload = {
                                        "id": stream_chunk_id,
                                        "object": "chat.completion.chunk",
                                        "created": int(time.time()),
                                        "model": stream_served_model,
                                        "choices": [
                                            {
                                                "index": 0,
                                                "delta": {"role": "assistant", "tool_calls": tool_calls},
                                                "finish_reason": None,
                                            }
                                        ],
                                        "supremeai": stream_brand,
                                    }
                                    yield f"data: {json.dumps(chunk_payload)}\n\n"
                                elif text:
                                    acc.append(text)
                                    stream_tail = (stream_tail + text)[-tail_n:]
                                    if not started:
                                        # বাংলা মন্তব্য (quality-guard): pre-emit gate —
                                        # প্রথম yield-এর আগেই লুপ ধরা পড়লে এই
                                        # candidate-এর একটি ফ্রেমও বেরোয় না।
                                        pending.append(text)
                                        joined = "".join(pending)
                                        if _seam('is_degenerate_repetition') and _seam('is_degenerate_repetition')(joined):
                                            call_latency = (time.monotonic() - call_start) * 1000
                                            pool = _seam('squad').pools.get(provider) if _seam('squad') else None
                                            if pool:
                                                pool.report_injury(slot, 502, call_latency)
                                            _seam('_adaptive_routes')["api-pool"].record(call_latency, success=False)
                                            logger.warning(
                                                "[stream] Provider %s slot %s emitted a degenerate repetition loop before first token; failing over.",
                                                provider,
                                                slot.name,
                                            )
                                            acc.clear()
                                            pending.clear()
                                            break
                                        if len(joined) >= _STREAM_QUALITY_GATE_CHARS:
                                            started = True
                                            for chunk_text in pending:
                                                yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                                            pending.clear()
                                    else:
                                        # বাংলা মন্তব্য (quality-guard): mid-stream
                                        # watchdog — প্রতিটি delta-র পরে tail পরীক্ষা;
                                        # লুপ গঠিত হওয়া মাত্রই আবর্জনার ধারা বন্ধ।
                                        if _seam('is_degenerate_repetition') and _seam('is_degenerate_repetition')(stream_tail, tail_chars=tail_n):
                                            logger.warning(
                                                "[stream] Provider %s mid-stream repetition loop detected; stopping the stream.",
                                                provider,
                                            )
                                            break
                                        yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, text, False, stream_brand))}\n\n"
                                continue
                            if kind == "error":
                                # বাংলা মন্তব্য (root-cause honesty): upstream-এর আসল
                                # error কারণ ধরে রাখি। আগে এই লাইনটা ছিল না বলে কোনো
                                # candidate-এর প্রকৃত ব্যর্থতা (quota/policy/400)
                                # হারিয়ে যেত — এখন লগে পূর্ণ কারণ থাকে এবং রেসপন্সে
                                # শুধু নিরাপদ (_safe_stream_error) রূপ যায়।
                                _raw_stream_err = data.get("error")
                                if isinstance(_raw_stream_err, dict):
                                    _raw_stream_err = _raw_stream_err.get("message") or json.dumps(
                                        _raw_stream_err
                                    )
                                if _raw_stream_err:
                                    last_stream_err = str(_raw_stream_err)
                                    _safe_candidate = _safe_stream_error(last_stream_err)
                                    if stream_quota_err is None and (
                                        "quota" in _safe_candidate
                                        or "rate-limited" in _safe_candidate
                                    ):
                                        stream_quota_err = last_stream_err
                                if pending:
                                    # বাংলা মন্তব্য: pending বাফার ইতিমধ্যে প্রতি delta-তে
                                    # quality-gate পাস করেছে — upstream ব্যর্থ হলেও বৈধ
                                    # আংশিক টেক্সট ইউজার দেখবে (আগের চুক্তি অটুট)।
                                    started = True
                                    for chunk_text in pending:
                                        yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                                    pending.clear()
                                if started:
                                    logger.warning("[stream] Provider %s failed mid-stream.", provider)
                                    break
                                call_latency = (time.monotonic() - call_start) * 1000
                                pool = _seam('squad').pools.get(provider) if _seam('squad') else None
                                if pool:
                                    pool.report_injury(slot, data.get("status", 500), call_latency)
                                _seam('_adaptive_routes')["api-pool"].record(call_latency, success=False)
                                logger.warning(
                                    f"[stream] Provider {provider} slot {slot.name} failed before stream start: {last_stream_err}. "
                                    f"Failing over to next squad player..."
                                )
                                break
                        # বাংলা মন্তব্য: for-else — [DONE]/error ছাড়া upstream EOF হলে
                        # বাফারে জমা বৈধ আংশিক টেক্সট ইউজারকে দিয়ে নেই (আগের চুক্তি);
                        # লুপ break (failover/abort) হলে else চলে না।
                        else:
                            if pending:
                                started = True
                                for chunk_text in pending:
                                    yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                                pending.clear()
                    except asyncio.TimeoutError:
                        if pending and not started:
                            # বাংলা মন্তব্য: বাফার ইতিমধ্যে quality-gate পাস করেছে —
                            # timeout হলেও বৈধ আংশিক টেক্সট ইউজার দেখবে।
                            started = True
                            for chunk_text in pending:
                                yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                            pending.clear()
                        if not started:
                            call_latency = (time.monotonic() - call_start) * 1000
                            logger.warning(
                                "[stream] First-token timeout (%.1fs) provider=%s slot=%s model=%s; failing over.",
                                _seam('CHAT_FIRST_TOKEN_TIMEOUT_S'),
                                provider,
                                slot.name,
                                body.get("model"),
                            )
                            pool = _seam('squad').pools.get(provider) if _seam('squad') else None
                            if pool:
                                pool.report_injury(slot, 504, call_latency)
                            _seam('_adaptive_routes')["api-pool"].record(call_latency, success=False)
                            continue
                        logger.warning("[stream] Provider %s stream read timed out mid-stream.", provider)
                    except Exception as exc:
                        if pending and not started:
                            started = True
                            for chunk_text in pending:
                                yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                            pending.clear()
                        logger.warning("[stream] candidate %s failed: %s", provider, type(exc).__name__)
                    finally:
                        try:
                            await stream_iter.aclose()
                        except Exception as exc:
                            logger.debug("Stream iterator close failed (%s)", type(exc).__name__)

                    if started:
                        break  # Never replay text or tool deltas from another slot.

                # বাংলা: কোনো টোকেন আসার আগেই সব stream candidate ব্যর্থ হলে ইউজারকে
                # সরাসরি "Upstream stream failed" না দিয়ে একবার দ্রুত non-stream
                # fallback চেষ্টা করি — সাময়িক stream ব্যর্থতাতেও উত্তর পাওয়া যাবে।
                if not completed and not started and candidates:
                    ns_body = {**body, "stream": False}
                    # বাংলা মন্তব্য: text fallback 8s cap-এ চলে, কিন্তু vision
                    # fallback-এ ছবিসহ VLM উত্তরের জন্য পূর্ণ multimodal deadline লাগে।
                    fb_timeout = (
                        _vision_route_deadline_s() if has_image else min(8.0, stream_deadline_s)
                    )
                    for provider, slot in candidates[:2]:
                        try:
                            status, response_data = await asyncio.wait_for(
                                _seam('forward_chat_completion')(
                                    provider,
                                    slot.key,
                                    ns_body,
                                    slot=slot,
                                    deadline_s=fb_timeout,
                                ),
                                timeout=fb_timeout,
                            )
                        except Exception:
                            continue
                        if 200 <= status < 300 and isinstance(response_data, dict):
                            choices = response_data.get("choices") or []
                            msg = choices[0].get("message") if choices and isinstance(choices[0], dict) else {}
                            fb_text = (msg.get("content") or "") if isinstance(msg, dict) else ""
                            if fb_text.strip() and not _seam('is_degenerate_repetition')(fb_text):
                                last_brand = _seam('build_brand')("api", provider, stream_served_model)
                                acc.append(fb_text)
                                started = True
                                completed = True
                                yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, fb_text, False, last_brand))}\n\n"
                                break

                # বাংলা (plan 0.3): stream + non-stream fallback দুটোই ব্যর্থ
                # হলে OCR টেক্সট দিয়ে text-mode non-stream চেষ্টা — সফল হলে
                # degraded লেবেলসহ একই SSE ফ্রেমে উত্তর যায়।
                if not completed and not started and _vision_fallback_body is not None:
                    for provider, slot in candidates[:2]:
                        try:
                            status, response_data = await asyncio.wait_for(
                                _seam('forward_chat_completion')(
                                    provider,
                                    slot.key,
                                    _vision_fallback_body,
                                    slot=slot,
                                    deadline_s=fb_timeout,
                                ),
                                timeout=fb_timeout,
                            )
                        except Exception:
                            continue
                        if 200 <= status < 300 and isinstance(response_data, dict):
                            choices = response_data.get("choices") or []
                            msg = choices[0].get("message") if choices and isinstance(choices[0], dict) else {}
                            fb_text = (msg.get("content") or "") if isinstance(msg, dict) else ""
                            if fb_text.strip() and not _seam('is_degenerate_repetition')(fb_text):
                                last_brand = _seam('build_brand')("api", provider, stream_served_model)
                                last_brand["degraded"] = "vision-text-fallback"
                                acc.append(fb_text)
                                started = True
                                completed = True
                                yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, fb_text, False, last_brand))}\n\n"
                                break

                if not completed:
                    # বাংলা মন্তব্য: রেসপন্সে শুধু allowlist-পরিষ্কৃত কারণ যায় —
                    # আসল কারণ লগে থাকে (CWE-209: upstream/exception text নয়)।
                    error = format_stream_failure_error(
                        started=started,
                        stream_quota_err=stream_quota_err,
                        last_stream_err=last_stream_err,
                        tried_providers=stream_tried_providers,
                        safe_stream_error=_safe_stream_error,
                    )
                    yield f"data: {json.dumps({'error': error, 'supremeai': last_brand})}\n\n"
                    yield "data: [DONE]\n\n"
                    return

                full_text = "".join(acc)
                if conv_id and full_text:
                    try:
                        if not _seam('append_canonical_message'):
                            raise RuntimeError("Conversation storage unavailable")
                        await asyncio.to_thread(
                            _seam('append_canonical_message'),
                            conv_id,
                            "assistant",
                            full_text,
                            user_id=user_id,
                            provider="dynamic-squad",
                            model=stream_served_model,
                            metadata={"supremeai": last_brand, "stream": True},
                        )
                    except Exception as exc:
                        logger.warning("Failed to persist streamed assistant message (%s)", type(exc).__name__)
                        yield f"data: {json.dumps({'error': 'Conversation storage unavailable', 'supremeai': last_brand})}\n\n"
                        yield "data: [DONE]\n\n"
                        return
                final_chunk = _format_sse_chunk(stream_chunk_id, stream_served_model, "", True, last_brand)
                if saw_tool_calls:
                    final_chunk["choices"][0]["finish_reason"] = "tool_calls"
                yield f"data: {json.dumps(final_chunk)}\n\n"
                yield "data: [DONE]\n\n"

            # Stream started: everything before the first body byte is now
            # measured. The generator itself is NOT instrumented (per-chunk
            # timing would add overhead to the path this protects).
            trace.mark("upstream")
            trace.log()
            return StreamingResponse(
                squad_true_stream_generator(),
                media_type="text/event-stream",
                headers={
                    "X-SupremeAI-Provider": "supremeai-dynamic-squad",
                    "X-SupremeAI-Slot": "adaptive-route",
                    "X-SupremeAI-Tier": "free-tier-adaptive",
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",
                    "Server-Timing": trace.server_timing(),
                },
            )

        # বাংলা মন্তব্য: vision হলে multimodal budget — text envelope-এ ছবিসহ
        # উত্তর অসম্ভব (root-cause fix, উপরের stream পথের সাথে সামঞ্জস্যপূর্ণ)।
        ns_deadline_s = (
            _vision_route_deadline_s() if has_image else _route_deadline_for(requested_model)
        )
        # বাংলা (plan 0.3): vision candidate-গুলো ব্যর্থ হলে শেষ সুযোগ হিসেবে
        # text-mode fallback (OCR টেক্সটসহ) একই candidate তালিকা দিয়ে চেষ্টা —
        # সফল হলে brand-এ degraded লেবেল। বডি/বাজেট আলাদা লুপে, মূল লুপ
        # অপরিবর্তিত।
        _vision_fb_deadline_s = ns_deadline_s
        route_deadline = time.monotonic() + ns_deadline_s
        for provider, slot in candidates:
            remaining = route_deadline - time.monotonic()
            if remaining <= 0:
                logger.warning(
                    "Route deadline (%.1fs, budget for %s) exceeded; stopping provider failover.",
                    ns_deadline_s,
                    requested_model,
                )
                break
            slot.total_calls += 1
            call_start = time.monotonic()
            if provider not in _ns_tried_providers:
                _ns_tried_providers.append(provider)

            try:
                status, response_data = await asyncio.wait_for(
                    _seam('forward_chat_completion')(
                        provider,
                        slot.key,
                        body,
                        slot=slot,
                        deadline_s=remaining,
                    ),
                    timeout=remaining,
                )
            except asyncio.TimeoutError:
                status, response_data = 504, {"error": "API route deadline exceeded"}
            except Exception as exc:
                # বাংলা (CWE-209): exception বার্তা response-body-তে যায় না — লগে থাকে।
                logger.warning("api-pool upstream failed (%s)", type(exc).__name__)
                status, response_data = 500, {"error": "upstream request failed"}
            call_latency = (time.monotonic() - call_start) * 1000
            if status == 429:
                _ns_saw_429 = True

            # বাংলা মন্তব্য (quality-guard): degenerate repetition loop একটি
            # 2xx response-এও আসতে পারে (adapter স্তর প্রথমেই ধরে, এটি
            # defense-in-depth-এর দ্বিতীয় স্তর)। এমন slot-কে ব্যর্থ ধরে
            # পরবর্তী squad player-এ fail over করি — লুপ-টেক্সট কখনো
            # persist, brand বা return হবে না।
            if (
                200 <= status < 300
                and isinstance(response_data, dict)
                and _seam('is_degenerate_repetition')
                and _seam('is_degenerate_repetition')(extract_choice_text(response_data))
            ):
                logger.warning(
                    "Squad slot %s (%s) returned a degenerate repetition loop; failing over.",
                    slot.name,
                    provider,
                )
                status = 502
                response_data = {"error": "Degenerate repetition loop detected (quality guard)"}

            if 200 <= status < 300 and isinstance(response_data, dict):
                _seam('squad').report_success(provider, slot, call_latency)
                _seam('_adaptive_routes')["api-pool"].record(call_latency, success=True)
                # 1. Enforce SupremeAI Sole Identity branding
                served_model = requested_model or "supremeai-api"
                response_data["model"] = served_model
                response_data["supremeai"] = _seam('build_brand')("api", provider, served_model)

                try:
                    response_data, chat_content = sanitize_response_payload(
                        response_data, _seam('validate_and_sanitize'), logger
                    )
                except HTTPException as sanitize_exc:
                    # বাংলা মন্তব্য (live audit 2027-01-01, #nonstream-stub): শুধু
                    # quality guard-এর stub/broken content rejection-এই পরের slot-এ
                    # fail over করব। Sanitizer unavailable (503), crash (500), বা
                    # malformed tool_calls (500) আগের মতোই fail-closed re-raise হবে।
                    cause = sanitize_exc.__cause__
                    if not (
                        isinstance(cause, ValueError)
                        and "stub or broken content rejected" in str(cause)
                    ):
                        raise
                    logger.warning(
                        "Squad slot %s (%s) content rejected by quality guard (%s); failing over.",
                        slot.name,
                        provider,
                        cause,
                    )
                    status = 502
                    response_data = {"error": "Content rejected by quality guard (stub or broken reply)"}
                else:
                    headers = {
                        "X-SupremeAI-Provider": "supremeai-dynamic-squad",
                        "X-SupremeAI-Slot": "adaptive-route",
                        "X-SupremeAI-Tier": "free-tier-adaptive",
                    }
                    await persist_assistant_reply(
                        conv_id=conv_id,
                        chat_content=chat_content,
                        user_id=user_id,
                        served_model=served_model,
                        supremeai_meta=response_data.get("supremeai"),
                        append_fn=_seam('append_canonical_message'),
                        logger_obj=logger,
                    )

                    # Streaming chunk generator for Kilo Code / IDEs
                    # (Audit P0-5: removed the fake word-by-word re-simulation —
                    # streaming clients are now served by the live upstream proxy
                    # branch above, before any buffering happens.)
                    trace.mark("upstream")
                    trace.provider = provider
                    trace.log()
                    headers["Server-Timing"] = trace.server_timing()
                    return JSONResponse(status_code=status, content=response_data, headers=headers)

            pool = _seam('squad').pools.get(provider)
            if pool:
                pool.report_injury(slot, status, call_latency)
            _seam('_adaptive_routes')["api-pool"].record(call_latency, success=False)

            logger.warning(f"Squad slot {slot.name} failed ({status}), failing over to next squad player...")

    # বাংলা (plan 0.3): vision পথ সম্পূর্ণ ব্যর্থ — OCR টেক্সট থাকলে একবার
    # text-mode চেষ্টা (brand-এ degraded), নইলে আগের সৎ 502।
    if _vision_fallback_body is not None and not _vision_fallback_tried and _seam('squad'):
        _vision_fallback_tried = True
        fb_deadline = time.monotonic() + _vision_fb_deadline_s
        for provider, slot in candidates:
            remaining = fb_deadline - time.monotonic()
            if remaining <= 0:
                break
            slot.total_calls += 1
            call_start = time.monotonic()
            try:
                status, response_data = await asyncio.wait_for(
                    _seam('forward_chat_completion')(
                        provider,
                        slot.key,
                        _vision_fallback_body,
                        slot=slot,
                        deadline_s=remaining,
                    ),
                    timeout=remaining,
                )
            except asyncio.TimeoutError:
                status, response_data = 504, {"error": "API route deadline exceeded"}
            except Exception as exc:
                logger.warning("vision text-fallback upstream failed (%s)", type(exc).__name__)
                status, response_data = 500, {"error": "upstream request failed"}
            call_latency = (time.monotonic() - call_start) * 1000
            if (
                200 <= status < 300
                and isinstance(response_data, dict)
                and _seam('is_degenerate_repetition')
                and _seam('is_degenerate_repetition')(extract_choice_text(response_data))
            ):
                logger.warning(
                    "Squad slot %s returned a degenerate repetition loop in vision text-fallback; failing over.",
                    slot.name,
                )
                status = 502
                response_data = {"error": "Degenerate repetition loop detected (quality guard)"}
            if 200 <= status < 300 and isinstance(response_data, dict):
                _seam('squad').report_success(provider, slot, call_latency)
                _seam('_adaptive_routes')["api-pool"].record(call_latency, success=True)
                served_model = requested_model or "supremeai-api"
                response_data["model"] = served_model
                degraded_brand = _seam('build_brand')("api", provider, served_model)
                degraded_brand["degraded"] = "vision-text-fallback"
                response_data["supremeai"] = degraded_brand
                try:
                    response_data, chat_content = sanitize_response_payload(
                        response_data, _seam('validate_and_sanitize'), logger
                    )
                except HTTPException as sanitize_exc:
                    cause = sanitize_exc.__cause__
                    if not (
                        isinstance(cause, ValueError)
                        and "stub or broken content rejected" in str(cause)
                    ):
                        raise
                    logger.warning(
                        "Squad slot %s content rejected by quality guard (vision text-fallback); failing over.",
                        slot.name,
                    )
                    continue
                # degraded লেবেল sanitizer-এর পরেও টিকে থাকুক।
                if isinstance(response_data.get("supremeai"), dict):
                    response_data["supremeai"]["degraded"] = "vision-text-fallback"
                headers = {
                    "X-SupremeAI-Provider": "supremeai-dynamic-squad",
                    "X-SupremeAI-Slot": "adaptive-route",
                    "X-SupremeAI-Tier": "free-tier-adaptive",
                    "X-SupremeAI-Degraded": "vision-text-fallback",
                }
                await persist_assistant_reply(
                    conv_id=conv_id,
                    chat_content=chat_content,
                    user_id=user_id,
                    served_model=served_model,
                    supremeai_meta=response_data.get("supremeai"),
                    append_fn=_seam('append_canonical_message'),
                    logger_obj=logger,
                )
                trace.mark("upstream")
                trace.provider = provider
                trace.lane = "vision-text-fallback"
                trace.log()
                headers["Server-Timing"] = trace.server_timing()
                return JSONResponse(status_code=status, content=response_data, headers=headers)
            pool = _seam('squad').pools.get(provider)
            if pool:
                pool.report_injury(slot, status, call_latency)
            _seam('_adaptive_routes')["api-pool"].record(call_latency, success=False)
            logger.warning(
                "Squad slot %s vision text-fallback failed (%s), failing over...", slot.name, status
            )

    raise HTTPException(
        status_code=502,
        detail=format_nonstream_fallback_detail(
            has_image=has_image,
            saw_429=_ns_saw_429,
            tried_providers=_ns_tried_providers,
            relay_failure_detail=_relay_failure_detail,
        ),
    )
