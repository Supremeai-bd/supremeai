"""streaming slice of gateway.service.chat_completion — moved verbatim (E1 split, #2081)."""
from __future__ import annotations

import asyncio
import os
import re
import time

# বাংলা মন্তব্য (root-cause honesty + CWE-209 সমঝোতা, 2026-12-07): আপস্ট্রিম
# error string সরাসরি response-এ পাঠানো নিষিদ্ধ (test_upstream_stream_errors_
# do_not_leak_into_sse — টোকেন/হোস্ট-ডিটেইল লিক হতে পারে)। কিন্তু জেনেরিক
# "Upstream stream failed" দিলে ইউজার আসল কারণ (quota/policy/deadline) কখনোই
# বোঝে না। সমাধান: শুধু আমাদের নিজস্ব স্ট্যাটিক, রহস্যহীন মেসেজগুলো allowlist-
# এর মাধ্যমে পাস হয়, বাকি সব (exception text, upstream body, host/token
# ডিটেইল) জেনেরিকে নেমে যায়। লগে সবসময় পূর্ণ কারণ থাকে (server-side)।
_SAFE_STREAM_ERROR_RES: tuple = (
    re.compile(r"^No approved free model available$"),
    re.compile(r"^Vision model unavailable: [A-Za-z0-9 ,.()/-]{1,160}$"),
    re.compile(r"^Gemini quota exhausted or rate-limited$"),
    re.compile(r"^(Vision model unavailable: [A-Za-z0-9 ,.()/-]{1,160}|Gemini quota exhausted or rate-limited|Provider [A-Za-z0-9_-]+ rate-limited \(429\) on all available models|No approved free model available) \(tried: [A-Za-z0-9_-]+(?:, [A-Za-z0-9_-]+){0,11}\)$"),
    re.compile(r"^Provider [A-Za-z0-9_-]+ rate-limited \(429\) on all available models$"),
    re.compile(r"^Provider model discovery failed$"),
    re.compile(r"^Unknown provider: [A-Za-z0-9_-]+$"),
    re.compile(r"^Provider [A-Za-z0-9_-]+ cascade deadline exceeded$"),
    re.compile(r"^Degenerate repetition loop detected from model [A-Za-z0-9._:/-]+$"),
    re.compile(r"^Provider [A-Za-z0-9_-]+ model [A-Za-z0-9._:/-]+ timed out$"),
    re.compile(r"^Provider [A-Za-z0-9_-]+ returned [1-5][0-9]{2}$"),
    re.compile(r"^Upstream (returned|provider returned|stream) [A-Za-z0-9 ,.-]{1,120}$"),
    re.compile(r"^API route deadline exceeded$"),
    re.compile(r"^Upstream stream failed$"),
    re.compile(r"^Conversation storage unavailable$"),
    re.compile(r"^Stream interrupted$"),
)

def _safe_stream_error(raw: str) -> str:
    """নিরাপদ (নিজস্ব স্ট্যাটিক) মেসেজ হলে সেটা দেখায়, নাহলে জেনেরিক ফলব্যাক।

    যেকোনো exception text / upstream body / host-token ডিটেইল allowlist-এর
    বাইরে থাকে বলে জেনেরিকে নেমে যায় — আসল কারণ লগে সুরক্ষিত।
    """
    text = str(raw or "").strip()[:200]
    if text and any(pat.match(text) for pat in _SAFE_STREAM_ERROR_RES):
        return text
    return "Upstream stream failed"

# How long SSE keep-alives may hold a stream open past the first-token window.
# A relay that buffers a slow engine answers in 10-25s; the engine's own request
# timeout (25s) is the real bound, this is the last line of defence.
CHAT_STREAM_HEARTBEAT_CEILING_S = float(
    os.getenv("CHAT_STREAM_HEARTBEAT_CEILING_S", "45")
)

async def _aiter_stream_first_token(
    stream_iter,
    *,
    connect_timeout_s: float,
    first_token_timeout_s: float,
    route_deadline: float | None = None,
    heartbeat_ceiling_s: float | None = None,
):
    """Yield ``(kind, data)`` from ``stream_iter``, enforcing time-to-first-token.

    * Before the first ``("status")`` item: apply ``connect_timeout_s``.
    * After status, until the first ``("event")`` carrying text or tool_calls:
      apply ``first_token_timeout_s``; once that token arrives the stream is
      committed and items are yielded without an extra timeout.
    * Raise ``asyncio.TimeoutError`` if the first token does not arrive in time, so
      the caller can fail over to the next candidate before forwarding anything
      downstream (headers alone are not treated as success).

    ``("heartbeat")`` items are SSE keep-alives. They *extend* the first-token
    window by one more ``first_token_timeout_s``, up to ``heartbeat_ceiling_s``
    measured from entry. The timeout exists to detect an upstream that has gone
    quiet; an upstream that keeps proving it is alive is not that, and killing it
    at 8s was the reason a buffered web engine (which takes 10-25s to answer and
    then sends everything at once) could never serve a streamed request. The
    ceiling keeps a chatty-but-stuck upstream from holding the slot forever, and
    ``route_deadline`` still caps the whole route.
    """
    entered = time.monotonic()
    ceiling = (
        entered + heartbeat_ceiling_s
        if heartbeat_ceiling_s is not None
        else float("inf")
    )
    deadline = time.monotonic() + connect_timeout_s
    committed = False
    while True:
        try:
            if committed:
                item = await stream_iter.__anext__()
            else:
                attempt_deadline = deadline if route_deadline is None else min(deadline, route_deadline)
                remaining = attempt_deadline - time.monotonic()
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                item = await asyncio.wait_for(stream_iter.__anext__(), timeout=remaining)
        except StopAsyncIteration:
            return
        kind, data = item
        if kind == "heartbeat":
            if not committed and ceiling > entered:
                deadline = min(
                    max(deadline, time.monotonic()) + first_token_timeout_s, ceiling
                )
            continue
        if kind == "status":
            deadline = time.monotonic() + first_token_timeout_s
        elif kind == "event" and not committed:
            if (data.get("delta") or "") or data.get("tool_calls"):
                committed = True
        yield kind, data
