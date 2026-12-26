"""gateway/service/chat_tool_loop.py — server-side tool loop for the plain chat path.

বাংলা: CAPABILITY_REALITY_MATRIX §4.1 — "A tool-calling loop on the chat path
(OpenAI ``tools`` semantics) with an identity- and allowlist-gated tool
registry." এই মডিউল সেটাই: client ``execute_tools: true`` দিলে গেটওয়ে নিজে
সীমিত ReAct-চক্র চালায় — মডেলের tool_calls দেখে allowlisted সার্ভার-টুল
চালায়, ফল ফেরত পাঠায়, চূড়ান্ত উত্তর পর্যন্ত (বা বাজেট শেষ হওয়া পর্যন্ত)।

Design contracts (সততা ও নিরাপত্তা মতবাদ):
- Trigger (#teach wiring): ``execute_tools: true`` (``tools`` ঐচ্ছিক — না
  থাকলে সার্ভার ``openai_tool_schemas()`` দিয়ে ভরায়) অথবা auto-mode:
  গভীর জ্ঞান-প্রশ্নে মডেল নিজেই web_search/open_url দিয়ে পৃষ্ঠা খুলতে
  পারে (kill-switch ``SUPREMEAI_AUTO_TOOLS=0``; greeting/chat/সৃজনশীলে নয়)।
- Identity gate: রুট-স্তরে ইতিমধ্যে authenticated caller; guest নীতি chat-এর মতোই।
- Allowlist gate: রেজিস্ট্রির বাইরের কোনো টুল কখনো চলে না — মডেল চাইলেও সৎ
  refusal result ফেরত যায়, কোনো ইমপ্লিসিট এক্সিকিউশন নেই।
- R0 read-only টুল মাত্র (web_search, open_url) — কোনো state-changing টুল নেই,
  তাই HITL/R2 গেটের দরকার হয় না; state-changing দরকার হলে governed agent
  surface (`POST /api/agent/chat`) — সেটাই SSOT।
- Bounded: MAX_TOOL_ITERATIONS round-trip, MAX_TOOL_CALLS_PER_TURN কল, প্রতি
  কলে TOOL_TIMEOUT_S। বাজেট শেষে response-এর ``finish_reason: "tool_calls"``
  অক্ষত থাকে — ক্লায়েন্ট নিজে loop চালিয়ে দিতে পারে (OpenAI semantics)।
- Tool results সর্বদা DATA (JSON string) — prompt-injection-যোগ্য নির্দেশ নয়।
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from .tool_schema_gate import validate_tool_arguments

logger = logging.getLogger("supremeai.chat_tool_loop")

MAX_TOOL_ITERATIONS = 3
MAX_TOOL_CALLS_PER_TURN = 4
TOOL_TIMEOUT_S = 12.0
MAX_RESULT_CHARS = 4000


class ToolExecutionError(RuntimeError):
    """টুল চালাতে না পারলে সৎ এরর-রেজাল্ট — কখনো বানানো সাফল্য নয়।"""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., dict[str, Any]]  # sync — থ্রেডে চলে


# --------------------------------------------------------------------------- #
# R0 read-only handlers — বিদ্যমান SSRF-safe পাইপলাইন পুনঃব্যবহার (DRY)।
# --------------------------------------------------------------------------- #
def _web_search_handler(query: str, max_results: int = 5) -> dict[str, Any]:
    """SSOT ``core.search.web_search`` — এখানে কোনো নিজস্ব স্ক্র্যাপিং নেই।"""
    if not isinstance(query, str) or not query.strip():
        raise ToolExecutionError("web_search requires a non-empty 'query' string")
    try:
        from core.search import web_search  # lazy: boot light + fail-honest
    except Exception as exc:  # সৎ অসহায়ত্ব-রেজাল্ট — ব্যর্থতা বানানো সাফল্য নয়
        raise ToolExecutionError(f"web_search is unavailable: {type(exc).__name__}") from exc
    limit = 5
    if isinstance(max_results, int) and not isinstance(max_results, bool):
        limit = max(1, min(int(max_results), 5))
    results = web_search(query.strip(), limit)
    items = []
    for row in (results if isinstance(results, list) else [])[:limit]:
        if isinstance(row, dict):
            items.append(
                {
                    "title": str(row.get("title") or "")[:200],
                    "url": str(row.get("url") or row.get("link") or "")[:500],
                    "snippet": str(row.get("snippet") or row.get("body") or "")[:400],
                }
            )
    return {"query": query.strip(), "results": items}


def _open_url_handler(url: str) -> dict[str, Any]:
    """``url_open.fetch_url_context`` — SSRF allowlist + redirect re-validation
    + kill-switch সহ সম্পূর্ণ বিদ্যমান সুরক্ষিত পথ; এখানে নতুন নেটওয়ার্ক কোড নেই।"""
    if not isinstance(url, str) or not url.strip():
        raise ToolExecutionError("open_url requires a non-empty 'url' string")
    try:
        from gateway.service.url_open import fetch_url_context
    except ImportError:  # pragma: no cover - flat layout fallback
        from service.url_open import fetch_url_context  # type: ignore[no-redef]
    outcome = fetch_url_context([{"role": "user", "content": url.strip()}])
    if not outcome:
        # সৎ ব্যর্থতা (kill-switch, অভ্যন্তরীণ হোস্ট, fetch error) — মডেল জানবে।
        return {"url": url.strip(), "error": "page could not be opened"}
    page = outcome.get("page")
    if not isinstance(page, dict) or not page.get("success"):
        return {"url": outcome.get("url") or url.strip(), "error": "page could not be opened"}
    return {
        "url": outcome.get("url") or url.strip(),
        "title": str(page.get("title") or "")[:200],
        "content": str(page.get("content") or "")[:MAX_RESULT_CHARS],
        "links": [str(link) for link in (page.get("links") or [])[:8]],
    }


SERVER_TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="web_search",
        description=(
            "Search the web for fresh/current information. Returns top results "
            "as data (title/url/snippet). Cite only URLs returned here."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 5},
            },
            "required": ["query"],
        },
        handler=_web_search_handler,
    ),
    ToolSpec(
        name="open_url",
        description=(
            "Fetch the readable content of one public http(s) page (SSRF-"
            "protected). Returns title/content/links as data."
        ),
        parameters={
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
        handler=_open_url_handler,
    ),
)

_REGISTRY: dict[str, ToolSpec] = {spec.name: spec for spec in SERVER_TOOL_SPECS}


def openai_tool_schemas() -> list[dict[str, Any]]:
    """রেজিস্ট্রি থেকে OpenAI tools ফরম্যাট — client tools-এর সাথে মার্জ হয়।"""
    return [
        {
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
            },
        }
        for spec in SERVER_TOOL_SPECS
    ]


def should_run_tool_loop(body: dict[str, Any]) -> bool:
    """tool-loop চালাবে কি না (#teach wiring): explicit opt-in বা auto-mode।

    - ``execute_tools: true`` → সর্বদা (``tools`` থাকুক বা নাথাকুক — সার্ভার
      রেজিস্ট্রি দিয়ে ভরায়; আগের মতো client-কে schema পাঠাতে বাধ্য নয়)।
    - নাহলে auto-mode (``SUPREMEAI_AUTO_TOOLS``, default on): শেষ user বার্তা
      গভীর জ্ঞান-প্রশ্ন (``web_grounding.classify_query == 'factual'``) হলে —
      মডেল নিজেই web_search/open_url দিয়ে পৃষ্ঠা খুলতে/তথ্য আনতে পারে।
    greeting/chat/সৃজনশীল অনুরোধ কখনো auto হয় না।

    বাংলা মন্তব্য (#2166): Studio-র সাধারণ চ্যাট (``/api/v1/stream/chat`` alias,
    ``gateway/service/openai_parity_routes.py``) একই ``_execute_chat_completion``
    ইঞ্জিনে যায় — তাই auto-mode সেখানেও প্রযোজ্য; "Studio normal chat কখনো
    tool loop চালায় না" ধারণাটি ভুল। on/off আচরণ
    ``gateway/tests/test_chat_tool_loop.py``-এর Studio regression test-এ পিন করা।
    """
    if os.getenv("SUPREMEAI_AUTO_TOOLS", "1").strip().lower() in {"0", "false", "off"}:
        return bool(body.get("execute_tools"))
    if body.get("execute_tools"):
        return True
    messages = body.get("messages")
    if not isinstance(messages, list):
        return False
    try:
        from gateway.service.web_grounding import classify_query
    except ImportError:  # pragma: no cover - flat layout fallback
        from service.web_grounding import classify_query  # type: ignore[no-redef]
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            return isinstance(content, str) and classify_query(content) == "factual"
    return False


async def _execute_tool_call_with_receipt(
    name: str, arguments_json: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """``execute_tool_call``-এর ভেতরের ধাপ + সত্য-রসিদ (#2165)।

    বাংলা: আগে ``info["executed"]``-এ প্রতিটি চেষ্টা করা টুলের নাম যেত — allowlist
    refusal, ভুল argument, timeout বা ব্যর্থতাও "executed" গোনা হতো। এখন প্রতিটি
    কলের রসিদ বলে কী আসলে ঘটেছে: গেট প্রত্যাখ্যান = ``blocked``, executor চলে কিন্তু
    যাচাইযোগ্য ফল নেই = ``failed``, সফল ও যাচাইকৃত = ``completed``।
    """
    from core.agents.framework.capability_receipts import evidence_digest, make_receipt

    def _receipt(status: str, detail: str | None = None, evidence: str | None = None) -> dict[str, Any]:
        return make_receipt(name or "unknown", status, executor="gateway", detail=detail, evidence=evidence)

    spec = _REGISTRY.get(name)
    if spec is None:
        return {
            "error": f"tool '{name}' is not allowlisted for server-side execution",
            "allowed_tools": sorted(_REGISTRY),
        }, _receipt("blocked", "tool is not allowlisted for server-side execution")
    try:
        parsed = json.loads(arguments_json) if isinstance(arguments_json, str) and arguments_json.strip() else {}
    except json.JSONDecodeError as exc:
        return {"error": f"invalid tool arguments: {exc}"}, _receipt("blocked", "invalid tool arguments")
    if not isinstance(parsed, dict):
        return {
            "error": "invalid tool arguments: must be a JSON object"
        }, _receipt("blocked", "invalid tool arguments: must be a JSON object")
    args: dict[str, Any] = parsed
    # বাংলা (issue #7 digest P0 #251): ঘোষিত ``parameters`` স্কিমা এখন
    # সার্ভার-সাইডেও enforce হয় — required key, টাইপ, বাউন্ড, অজানা key ও
    # আকার-বাজেট। Fail-closed: অবৈধ args হ্যান্ডলারে পৌঁছায় না।
    gate_error = validate_tool_arguments(spec.parameters, args)
    if gate_error is not None:
        return {
            "error": f"invalid tool arguments: {gate_error}"
        }, _receipt("blocked", f"schema gate: {gate_error}")
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(spec.handler, **args),
            timeout=TOOL_TIMEOUT_S,
        )
    except TypeError:
        # মডেল ভুল parameter পাঠিয়েছে — সৎ ব্যর্থতা, মডেল ঠিক করে চাইতে পারে।
        return {
            "error": f"invalid arguments for '{name}': expected {sorted(spec.parameters.get('properties', {}))}"
        }, _receipt("blocked", "invalid arguments: handler was not run")
    except TimeoutError:
        return {
            "error": f"'{name}' timed out after {TOOL_TIMEOUT_S:.0f}s"
        }, _receipt("failed", f"timed out after {TOOL_TIMEOUT_S:.0f}s")
    except ToolExecutionError as exc:
        return {"error": str(exc)}, _receipt("failed", str(exc))
    except Exception as exc:  # noqa: BLE001 - টুল কখনো লুপ ভাঙবে না
        logger.warning("[TOOL-LOOP] %s failed (%s)", name, type(exc).__name__)
        return {"error": f"'{name}' failed: {type(exc).__name__}"}, _receipt("failed", type(exc).__name__)
    text = json.dumps(result, ensure_ascii=False)
    payload = result if len(text) <= MAX_RESULT_CHARS else _truncate_json(result)
    if isinstance(result, dict) and result.get("error"):
        # হ্যান্ডলার চলেছে কিন্তু সৎ ব্যর্থতা দিয়েছে (যেমন SSRF-block / fetch error)।
        return {"result": payload}, _receipt("failed", str(result.get("error")))
    # বাংলা (audit P1 #2374): handler ফল দিয়েছে — তার digest-ই post-condition প্রমাণ।
    return {"result": payload}, _receipt("completed", evidence=evidence_digest(result))


async def execute_tool_call(name: str, arguments_json: str) -> dict[str, Any]:
    """একটি tool call → tool-result payload (role:"tool") এর content dict।

    বাংলা: allowlist বাইরে = স্পষ্ট refusal result; কোনো ক্ষেত্রেই exception
    উপরে ছড়ায় না — মডেল সর্বদা একটি সৎ tool result পায়।
    """
    payload, _receipt = await _execute_tool_call_with_receipt(name, arguments_json)
    return payload


def capability_receipts_summary(receipts: list[dict[str, Any]]) -> dict[str, Any]:
    """রসিদ + সমষ্টি স্ট্যাটাস — response-এর ``capability_receipts`` কী (#2165)।"""
    from core.agents.framework.capability_receipts import aggregate_status

    return {"receipts": list(receipts), "status": aggregate_status(receipts)}


def _truncate_json(result: dict[str, Any]) -> dict[str, Any]:
    """বড় ফলাফল সৎভাবে ছোট — কাটা হলেও বানানো নয়।"""
    trimmed = dict(result)
    for key, value in list(trimmed.items()):
        if isinstance(value, str) and len(value) > 1000:
            trimmed[key] = value[:1000] + "…[truncated]"
        elif isinstance(value, list) and len(value) > 8:
            trimmed[key] = value[:8]
    return trimmed


def _response_body(response: Any) -> dict[str, Any]:
    """upstream সিল (JSONResponse বা dict) → dict; ম্যালফর্মড = সৎ অভাব।"""
    if isinstance(response, dict):
        return response
    raw = getattr(response, "body", None)
    if isinstance(raw, (bytes, bytearray)):
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def extract_tool_calls(response_body: dict[str, Any]) -> list[dict[str, Any]]:
    """response থেকে বৈধ tool_calls তালিকা (malformed envelope = খালি তালিকা)।"""
    choices = response_body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return []
    message = choices[0].get("message")
    if not isinstance(message, dict):
        return []
    calls = message.get("tool_calls")
    if not isinstance(calls, list) or not calls:
        return []
    valid: list[dict[str, Any]] = []
    for call in calls:
        if not isinstance(call, dict):
            return []
        fn = call.get("function")
        if (
            isinstance(call.get("id"), str)
            and call["id"].strip()
            and call.get("type") == "function"
            and isinstance(fn, dict)
            and isinstance(fn.get("name"), str)
            and fn["name"].strip()
            and isinstance(fn.get("arguments"), str)
        ):
            valid.append(call)
        else:
            return []
    return valid


async def run_server_tool_loop(
    body: dict[str, Any],
    upstream_once: Callable[[dict[str, Any]], Awaitable[Any]],
    *,
    max_iterations: int = MAX_TOOL_ITERATIONS,
    receipt_sink: list[dict[str, Any]] | None = None,
) -> Any:
    """OpenAI tool round-trips — চূড়ান্ত উত্তর বা সৎ ``tool_calls`` টার্মিনাল।

    ``upstream_once`` প্রতি কলে একটি non-stream completion দেয় (response object
    বা dict)। ফেরত ``(response, info)`` — response হলো সর্বশেষ upstream
    response (branding/হেডার অক্ষত), info-তে সততা-মেটাডেটা: কত রাউন্ড ও কোন
    টুল চেষ্টা হয়েছে। বাজেট শেষেও শেষ response-এর tool_calls/finish_reason
    অক্ষত থাকে (OpenAI semantics-এ ক্লায়েন্ট চক্র চালিয়ে দিতে পারে)।

    বাংলা (#2165): ``receipt_sink`` দিলে প্রতিটি কলের সত্য-রসিদ সেখানে জমা হয় —
    চেষ্টা করা মানেই "executed" নয়; আর বাজেট শেষে ক্লায়েন্টের হাতে ফেরত যাওয়া
    কলগুলো ``queued`` (stage ``requested``) হিসেবে লেখা হয়। ``info``-র আকৃতি
    অপরিবর্তিত, তাই পুরনো কন্ট্রাক্ট ভাঙে না।
    """
    messages = body.get("messages")
    if not isinstance(messages, list):
        return await upstream_once(body), {"executed": [], "iterations": 0, "server_side": True}

    calls_executed: list[str] = []
    remaining_calls = MAX_TOOL_CALLS_PER_TURN
    response: Any = None
    iterations_used = 0

    for iteration in range(max(1, max_iterations)):
        iterations_used = iteration + 1
        iter_body = {
            **body,
            "messages": messages,
            "stream": False,
            "execute_tools": False,
            "_tool_iteration": True,
        }
        response = await upstream_once(iter_body)
        response_body = _response_body(response)
        tool_calls = extract_tool_calls(response_body)
        if not tool_calls:
            break
        if len(tool_calls) > remaining_calls:
            # ক্লায়েন্ট-সাইডে চক্র চালানোর জন্য tool_calls অক্ষত রেখে ফেরত।
            logger.info("[TOOL-LOOP] tool-call budget exhausted (%s pending)", len(tool_calls))
            if receipt_sink is not None:
                from core.agents.framework.capability_receipts import make_receipt

                for call in tool_calls:
                    fn = call.get("function") or {}
                    receipt_sink.append(
                        make_receipt(
                            str(fn.get("name") or "unknown"),
                            "queued",
                            executor="client",
                            stage="requested",
                            detail=(
                                "not processed server-side: tool-call budget exhausted; "
                                "returned to the client"
                            ),
                        )
                    )
            break

        _choices = response_body.get("choices") or [{}]
        _msg = _choices[0].get("message") if isinstance(_choices[0], dict) else {}
        assistant_message: dict[str, Any] = {
            "role": "assistant",
            "content": (_msg or {}).get("content"),
            "tool_calls": tool_calls,
        }
        messages.append(assistant_message)
        for call in tool_calls:
            fn = call.get("function") or {}
            result, receipt = await _execute_tool_call_with_receipt(
                str(fn.get("name") or ""), str(fn.get("arguments") or "")
            )
            calls_executed.append(str(fn.get("name") or ""))
            if receipt_sink is not None:
                receipt_sink.append(receipt)
            remaining_calls -= 1
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id"),
                    "content": json.dumps(result, ensure_ascii=False)[:MAX_RESULT_CHARS],
                }
            )

    info = {
        "executed": calls_executed,
        "iterations": iterations_used,
        "server_side": True,
    }
    return response, info


def completion_to_sse_chunks(final_body: dict[str, Any]) -> list[dict[str, Any]]:
    """চূড়ান্ত completion dict → OpenAI chat.completion.chunk সারি (stream র‍্যাপ)।"""
    created = int(final_body.get("created") or 0) or 1
    model = str(final_body.get("model") or "supremeai")
    choices = final_body.get("choices") or []
    message = (choices[0].get("message") if choices and isinstance(choices[0], dict) else {}) or {}
    finish = (choices[0].get("finish_reason") if choices and isinstance(choices[0], dict) else None) or "stop"
    chunk_id = str(final_body.get("id") or "chatcmpl-toolloop")

    def _chunk(delta: dict[str, Any], finish_reason: str | None) -> dict[str, Any]:
        return {
            "id": chunk_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
        }

    out = [_chunk({"role": "assistant", "content": ""}, None)]
    content = message.get("content")
    if isinstance(content, str) and content:
        out.append(_chunk({"content": content}, None))
    tool_calls = message.get("tool_calls")
    if isinstance(tool_calls, list) and tool_calls:
        out.append(_chunk({"tool_calls": tool_calls}, None))
    out.append(_chunk({}, finish))
    return out


__all__ = [
    "MAX_TOOL_CALLS_PER_TURN",
    "MAX_TOOL_ITERATIONS",
    "SERVER_TOOL_SPECS",
    "ToolSpec",
    "capability_receipts_summary",
    "completion_to_sse_chunks",
    "execute_tool_call",
    "extract_tool_calls",
    "openai_tool_schemas",
    "run_server_tool_loop",
]
