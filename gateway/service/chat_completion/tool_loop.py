"""tool_loop slice of gateway.service.chat_completion — moved verbatim (E1 split, #2081)."""
from __future__ import annotations

import json
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import _seam
from .core import _execute_chat_completion


async def _tool_loop_upstream(request: Request, body: dict[str, Any], x_supremeai_key: str | None) -> Any:
    """Tool-loop seam: production-এ _execute_chat_completion-এ রিকার্স
    (._tool_iteration ফ্ল্যাগে persistence/grounding/trivial বাদ); টেস্ট এই
    সিলটিই patch করে স্ক্রিপ্টেড upstream রেসপন্স দেয়।"""
    return await _execute_chat_completion(request, body, x_supremeai_key)

async def _run_server_tool_loop(request: Request, body: dict[str, Any], x_supremeai_key: str | None) -> Any:
    """OpenAI tools semantics-এ সীমিত সার্ভার-সাইড চক্র (execute_tools opt-in)।

    বাংলা: non-stream রিকোয়েস্ট = চূড়ান্ত upstream response-ই ফেরত (হেডার
    অক্ষত); stream রিকোয়েস্ট = লুপ অভ্যন্তরীণভাবে non-stream চালায়, শেষ
    উত্তর SSE chunk হিসেবে যায় (chat UI-দের জন্য)।
    """
    try:
        from gateway.service.chat_tool_loop import (
            capability_receipts_summary,
            completion_to_sse_chunks,
            run_server_tool_loop,
        )
    except ImportError:  # pragma: no cover - flat layout fallback
        from service.chat_tool_loop import (  # type: ignore[no-redef]
            capability_receipts_summary,
            completion_to_sse_chunks,
            run_server_tool_loop,
        )

    wants_stream = bool(body.get("stream"))
    # বাংলা মন্তব্য (#2165): প্রতিটি টুল-কলের সত্য-রসিদ আলাদা শীর্ষ-স্তরের কী-তে যায়;
    # `tool_loop` মেটাডেটার আকৃতি অপরিবর্তিত থাকে (পুরনো কন্ট্রাক্ট অক্ষুণ্ণ)।
    receipt_sink: list[dict[str, Any]] = []
    final_response, loop_info = await run_server_tool_loop(
        body,
        lambda b: _seam('_tool_loop_upstream')(request, b, x_supremeai_key),
        receipt_sink=receipt_sink,
    )

    # সততা-মেটাডেটা সব ফরমে যোগ: dict সরাসরি; response object হলে পুনর্গঠন।
    if isinstance(final_response, dict):
        final_body = dict(final_response)
        final_body["tool_loop"] = loop_info
        final_body["capability_receipts"] = capability_receipts_summary(receipt_sink)
    else:
        try:
            parsed = json.loads(final_response.body)
            final_body = parsed if isinstance(parsed, dict) else {}
        except Exception:  # noqa: BLE001 - ম্যালফর্মড রেসপন্সেও সৎ টার্মিনাল
            final_body = {}
        final_body["tool_loop"] = loop_info
        final_body["capability_receipts"] = capability_receipts_summary(receipt_sink)

    if not wants_stream:
        if isinstance(final_response, dict):
            return final_body
        keep_headers = {
            key: value
            for key, value in getattr(final_response, "headers", {}).items()
            if key.lower() not in {"content-length", "content-type"}
        }
        return JSONResponse(
            final_body,
            status_code=getattr(final_response, "status_code", 200),
            headers=keep_headers,
        )

    def _sse_iter():
        for chunk in completion_to_sse_chunks(final_body):
            yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        _sse_iter(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-SupremeAI-Provider": "supremeai-dynamic-squad"},
    )
