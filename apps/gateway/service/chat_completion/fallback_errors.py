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


def extract_image_fallback_text(body: dict, attachment_batch: object | None = None) -> str:
    """সব vision provider ব্যর্থ হলে text-mode fallback-এর ইনপুট (plan 0.3)।

    ছবি থেকে টেক্সট পাওয়ার পথ, ক্রম অনুসারে:
    1. ক্লায়েন্ট পাঠানো OCR/`extractedText` (message-level attachment ফিল্ড
       অথবা টেক্সট-পার্টের `[OCR: ...]` ব্লক) — client-extracted, সীমিত আকারে।
    2. ছবির data URL-এর বিহাইন্ডে থাকা বাইট থেকে server-side doc extraction
       (PDF টেক্সট-লেয়ার হলে; ছবিতে OCR নেই বলে honest empty)।

    কোনো পথেই ছবি বানিয়ে-বলা হয় না: টেক্সট না পেলে খালি স্ট্রিং — caller
    আগের মতোই সৎ 502 দেয়।
    """
    texts: list[str] = []

    def _push(value: object) -> None:
        if isinstance(value, str) and value.strip():
            texts.append(value.strip()[:12000])

    # 1a. message-level attachment extractedText (frontend OCR ফিল্ড)।
    messages = body.get("messages") if isinstance(body, dict) else None
    if isinstance(messages, list):
        for message in messages:
            if not isinstance(message, dict):
                continue
            for key in ("attachments", "attachment"):
                raw = message.get(key)
                items = raw if isinstance(raw, list) else [raw] if isinstance(raw, dict) else []
                for item in items:
                    if isinstance(item, dict):
                        _push(item.get("extractedText") or item.get("ocrText") or item.get("ocr"))
            # 1b. ইনলাইন [OCR: ...] / [Extracted text: ...] ব্লক (text parts-এ)।
            content = message.get("content")
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        _push_image_text_block(part["text"], texts)

    if texts:
        return "\n\n".join(dict.fromkeys(texts))[:24000]

    # 2. সার্ভার-সাইড: image_url data-URL বাইট → doc_extract (PDF/টেক্সট-লেয়ার)।
    try:
        from ..doc_extract import decode_attachment_data, extract_text
    except ImportError:  # pragma: no cover — flat deploy layout
        try:
            from service.doc_extract import decode_attachment_data, extract_text  # type: ignore[no-redef]
        except Exception:
            return ""
    urls: list[str] = []
    if isinstance(messages, list):
        for message in messages:
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "image_url":
                        url = (part.get("image_url") or {}).get("url")
                        if isinstance(url, str) and url.startswith("data:"):
                            urls.append(url)
    for url in urls[:4]:
        header, _, payload = url.partition(",")
        mime = header[5:].split(";")[0].strip().lower()
        raw, err = decode_attachment_data(payload)
        if err is not None or raw is None:
            continue
        result = extract_text(raw, mime, "")
        if result.ok and result.text.strip():
            _push(result.text)
    return "\n\n".join(dict.fromkeys(texts))[:24000]


def _push_image_text_block(text: str, out: list[str]) -> None:
    """`[OCR: ...]` / `[Extracted text: ...]` ইনলাইন ব্লক বের করে যোগ কর।"""
    lowered = text.lower()
    for marker in ("[ocr:", "[extracted text:"):
        start = lowered.find(marker)
        if start == -1:
            continue
        end = text.find("]", start + len(marker))
        if end == -1:
            continue
        block = text[start + len(marker) : end].strip()
        if block:
            out.append(block[:12000])
        return


def build_vision_text_fallback_body(body: dict, image_text: str) -> dict:
    """Vision ব্যর্থতার পর text-mode-এর জন্য বডি: ছবি-পার্ট সরিয়ে টেক্সট বসাও।

    ছবি-পার্টগুলো বাদ দিয়ে প্রতিটি মেসেজের টেক্সট অংশই থাকে; শেষ user
    মেসেজে image_text untrusted প্রসঙ্গ হিসেবে যোগ হয় যাতে মডেল প্রশ্নের
    উত্তর দিতে পারে। মূল বডি অপরিবর্তিত (deep-ish copy)।
    """
    import copy

    new_body = copy.deepcopy(body)
    messages = new_body.get("messages")
    if not isinstance(messages, list):
        return new_body
    last_user_index = -1
    for i, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, list):
            parts = [
                part
                for part in content
                if not (
                    isinstance(part, dict)
                    and "image" in str(part.get("type", "")).lower()
                )
            ]
            if parts:
                message["content"] = parts
            else:
                text_parts = [
                    p.get("text", "")
                    for p in content
                    if isinstance(p, dict) and isinstance(p.get("text"), str)
                ]
                message["content"] = "\n".join(text_parts)
        if message.get("role") == "user":
            last_user_index = i
    note = (
        "[Image text (extracted by client/server OCR — the image itself is "
        f"unavailable in text mode):\n{image_text}\n]"
    )
    if last_user_index >= 0:
        message = messages[last_user_index]
        content = message.get("content")
        if isinstance(content, list):
            content.append({"type": "text", "text": note})
            message["content"] = content
        elif isinstance(content, str):
            message["content"] = f"{content}\n\n{note}" if content.strip() else note
        else:
            message["content"] = note
    else:
        messages.append({"role": "user", "content": note})
    return new_body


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

