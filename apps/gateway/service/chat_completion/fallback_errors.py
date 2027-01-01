"""Helper functions for chat completion failure formatting and quality checks.

বাংলা মন্তব্য (#1129 B): core.py-এর line budget (1129L) রক্ষার জন্য stream/non-stream
fallback বার্তা ও degenerate repetition যাচাই আলাদা মডিউলে রাখা হয়েছে।
"""

from __future__ import annotations

from typing import Callable, Iterable


def sanitize_tried_providers(providers: Iterable[object], limit: int = 12) -> list[str]:
    return [
        str(p)
        for p in providers
        if p and all(ch.isalnum() or ch in "_-" for ch in str(p))
    ][:limit]


def format_stream_failure_error(
    *,
    started: bool,
    stream_quota_err: str | None,
    last_stream_err: str,
    tried_providers: Iterable[object],
    safe_stream_error: Callable[[str], str],
) -> str:
    if started:
        return "Stream interrupted"
    error = safe_stream_error(stream_quota_err or last_stream_err)
    tried_clean = sanitize_tried_providers(tried_providers)
    if error != "Upstream stream failed" and tried_clean:
        return f"{error} (tried: {', '.join(tried_clean)})"
    return error


def format_nonstream_fallback_detail(
    *,
    has_image: bool,
    saw_429: bool,
    tried_providers: Iterable[object],
    relay_failure_detail: str | None,
) -> str:
    tried_clean = sanitize_tried_providers(tried_providers)
    if has_image and saw_429:
        detail = "Vision model unavailable: all vision candidates exhausted"
        if tried_clean:
            detail += f" (tried: {', '.join(tried_clean)})"
    else:
        detail = "All sovereign AI providers and stealth relays are currently unavailable"
        if tried_clean:
            detail += f"; tried: {', '.join(tried_clean)}"
    if relay_failure_detail:
        detail = f"{detail}; last stealth relay failure: {relay_failure_detail}"
    return detail


def extract_choice_text(response_data: dict) -> str:
    choices = response_data.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    msg = choices[0].get("message")
    if isinstance(msg, dict):
        return str(msg.get("content") or "")
    if "text" in choices[0]:
        return str(choices[0].get("text") or "")
    return ""


def sanitize_response_payload(
    response_data: dict,
    sanitizer: Callable[[dict], dict] | None,
    logger_obj: object,
) -> tuple[dict, str]:
    from fastapi import HTTPException

    if sanitizer is None:
        raise HTTPException(status_code=503, detail="Response sanitization unavailable")
    try:
        sanitized = sanitizer(response_data)
    except Exception as exc:
        # বাংলা মন্তব্য (#3248): আগে শুধু exception-type লগ হতো — "Response
        # sanitization failed (ValueError)" দেখে কারণ বোঝা যেত না। message-ও
        # যোগ হলে লাইভ-ডিবাগ সম্ভব।
        logger_obj.warning("Response sanitization failed (%s): %s", type(exc).__name__, exc)
        raise HTTPException(status_code=500, detail="Response sanitization failed") from exc
    return sanitized, extract_choice_text(sanitized).strip()


async def persist_assistant_reply(
    *,
    conv_id: str | None,
    chat_content: str,
    user_id: str | None,
    served_model: str,
    supremeai_meta: object,
    append_fn: Callable | None,
    logger_obj: object,
) -> None:
    import asyncio

    from fastapi import HTTPException

    if not conv_id or not chat_content:
        return
    if not append_fn:
        raise HTTPException(status_code=503, detail="Conversation storage unavailable")
    try:
        await asyncio.to_thread(
            append_fn,
            conv_id,
            "assistant",
            chat_content,
            user_id=user_id,
            provider="dynamic-squad",
            model=served_model,
            metadata={"supremeai": supremeai_meta},
        )
    except Exception as exc:
        logger_obj.warning("Failed to persist assistant message (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Conversation storage unavailable") from exc

