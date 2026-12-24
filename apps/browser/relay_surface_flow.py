"""Surface-flow helpers: EngineStream + SSE completion + engine concurrency.

বাংলা (#teach): new_code_budget_guard-এর MONOLITH_GREW আটকাতে server.py থেকে
সরানো হয়েছে — আচরণ অপরিবর্তিত। server-এর global (যেমন _answer_cache,
engine_deltas — টেস্ট monkeypatch করে) রানটাইমে _relay() দিয়ে late-bind হয়।
"""
from __future__ import annotations

import asyncio
import os
from typing import Any, AsyncIterator, Optional, Tuple
import logging

logger = logging.getLogger(__name__)

try:
    from browser.surface_controls import cache_ttl_for, score_response_quality  # noqa: F401
except ImportError:  # flat layout (Docker image copies browser/*.py to /app)
    from surface_controls import cache_ttl_for, score_response_quality  # type: ignore[no-redef]  # noqa: F401


def _relay():
    """Late-bind the loaded relay server module (flat, package or __main__)."""
    import sys
    for name in ("server", "browser.server", "__main__"):
        mod = sys.modules.get(name)
        if mod is not None and getattr(mod, "engine_deltas", None):
            return mod
    raise RuntimeError("relay server module is not loaded")


class EngineStream:
    """Run one engine's delta iterator in a task and hand out deltas via a queue.

    The queue is not decoration. Waiting on an async generator's `__anext__` with
    `asyncio.wait_for` *cancels the generator* when the timeout fires, so a
    keep-alive implemented that way would kill the very request it was trying to
    keep alive. Here the engine runs independently and the writer only ever waits
    on the queue, so a silent engine costs a comment frame and nothing else.
    """

    def __init__(self, deltas: AsyncIterator[str]) -> None:
        self._queue: asyncio.Queue = asyncio.Queue()
        self._task = asyncio.create_task(self._pump(deltas))

    async def _pump(self, deltas: AsyncIterator[str]) -> None:
        try:
            async for delta in deltas:
                await self._queue.put(("delta", delta))
            await self._queue.put(("done", None))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - reported as an SSE error frame
            logger.debug("relay_surface_flow: pump task failed, emitting error frame")
            await self._queue.put(("error", exc))

    async def next(self, timeout: float) -> Tuple[str, Any]:
        return await asyncio.wait_for(self._queue.get(), timeout=timeout)

    async def aclose(self) -> None:
        if not self._task.done():
            self._task.cancel()
        try:
            await self._task
        except (asyncio.CancelledError, Exception) as close_exc:  # noqa: B014 - CancelledError is BaseException
            import logging
            logging.getLogger(__name__).debug("Stream task close (%s)", type(close_exc).__name__)


async def _limited_engine_deltas(engine_name: str, prompt: str, req_model: str) -> AsyncIterator[str]:
    """S1: ইঞ্জিন-স্ট্রিমের সম্পূর্ণ জীবনকালে concurrency সীমা ধরে রাখে
    (gen.close()-এ মুক্ত হয় — pump.aclose() সবসময় সেটা নিশ্চিত করে)।"""
    rel = _relay()
    async with rel._concurrency_limiter.acquire(engine_name):
        async for delta in rel.engine_deltas(engine_name, prompt, req_model):
            yield delta




def _cache_hit_frames(chunk_id: str, tenant_id: str, req_model: str, prompt: str, delivery: str = "cached") -> Optional[list]:
    """S6: ক্যাশ-হিটের SSE ফ্রেমগুলো, না থাকলে None (delivery লেবেল পরিবর্তনযোগ্য)।"""
    rel = _relay()
    cached_reply = rel._answer_cache.get(tenant_id, req_model, prompt)
    if not cached_reply:
        return None
    return [
        rel.sse_frame(
            rel.completion_chunk(
                chunk_id,
                model="supremeai-cache",
                content=cached_reply,
                role="assistant",
                meta={"channel": "w", "engine": "c", "tier": "Cache", "label": "surface cache", "stream": "sse"},
            )
        ),
        rel.sse_frame(
            rel.completion_chunk(
                chunk_id,
                model="supremeai-cache",
                finish_reason="stop",
                meta={"delivery": delivery, "deltas": 1},
            )
        ),
        "data: [DONE]\n\n",
    ]


async def _await_leader(chunk_id: str, tenant_id: str, req_model: str, prompt: str, sf_key: str, fut) -> Optional[list]:
    """S6+: চলমান লিডারের ভালো ফল ভাগ করে ফ্রেম; ব্যর্থে None (নিজের লুপে যাবে)।"""
    rel = _relay()
    try:
        shared, ok = await asyncio.wait_for(asyncio.shield(fut), timeout=60.0)
    except Exception as exc:
        logger.debug("relay_surface_flow: leader await failed")
        return None
    if not (ok and shared):
        return None
    rel._answer_cache.set(tenant_id, req_model, prompt, shared, ttl_s=cache_ttl_for(prompt))
    return _cache_hit_frames(chunk_id, tenant_id, req_model, prompt, delivery="joined")


async def sse_completion(prompt: str, req_model: str, user: str = "") -> AsyncIterator[str]:
    """Relay one completion as SSE frames, fastest engine first, commit at byte one.

    Fallback stays where it was: only *before* the first delta. Once a byte has
    been sent, switching engines would splice two answers together, so a
    mid-stream failure is reported as an error frame instead.
    """
    rel = _relay()
    chunk_id = "chatcmpl-stealth-relay-" + os.urandom(6).hex()
    tenant_id = (user or "").strip() or "default"

    # S6: ক্যাশ হিট — ইঞ্জিন ছোঁয়াই হয়নি: ০ খরচ, তাৎক্ষণিক।
    cached_frames = _cache_hit_frames(chunk_id, tenant_id, req_model, prompt)
    if cached_frames is not None:
        for frame in cached_frames:
            yield frame
        return

    order = rel._affinity_order(rel.available_engines(), (user or "").strip() or None)
    if not order:
        yield rel.sse_frame(
            {
                "error": {
                    "message": "every relay engine is switched off by the operator",
                    "type": "operator_disabled",
                }
            }
        )
        yield "data: [DONE]\n\n"
        return
    # S6+: সমসাময়িক একই প্রশ্ন — লিডারের ডেল্টা লাইভ ভাগ (SSE fan-out, কোটা বাঁচে)।
    sf_key = rel._answer_cache.make_key(tenant_id, req_model, prompt)
    if (sf_fut := rel._single_flight.join(sf_key)) is not None:
        yield rel.sse_comment("joined")
        share = rel._single_flight.subscribe(sf_key)
        if share is not None:
            replay, queue = share
            pending = list(replay)
            deltas = 0
            served_model = "supremeai-relay"
            while True:
                if pending:
                    item = pending.pop(0)
                else:
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=rel.STREAM_HEARTBEAT_S)
                    except asyncio.TimeoutError as exc:
                        logger.debug("relay_surface_flow: sse wait timeout, sending keepalive")
                        yield rel.sse_comment("waiting")
                        continue
                if item[0] == "delta":
                    _, text, model, meta = item
                    served_model = model
                    deltas += 1
                    yield rel.sse_frame(
                        rel.completion_chunk(
                            chunk_id,
                            model=served_model,
                            content=text,
                            role="assistant" if deltas == 1 else None,
                            meta=meta if deltas == 1 else None,
                        )
                    )
                elif deltas == 0:
                    break  # কিছুই কমিট হয়নি — নিজের ইঞ্জিন-লুপে যায়
                elif item[1]:
                    yield rel.sse_frame(
                        rel.completion_chunk(
                            chunk_id, model=served_model, finish_reason="stop",
                            meta={"delivery": "joined", "deltas": deltas},
                        )
                    )
                    yield "data: [DONE]\n\n"
                    return
                else:
                    # লিডার মাঝপথে ভেঙেছে — কমিট হয়ে গেছে, তাই সৎ ত্রুটি-ফ্রেম
                    # ("commit at byte one" মতবাদ: ইঞ্জিন বদলালে উত্তর জোড়া লাগত)।
                    yield rel.sse_frame({"error": {"message": "relay engine failed mid-stream", "type": "upstream_error"}})
                    yield "data: [DONE]\n\n"
                    return
        else:
            joined = await _await_leader(chunk_id, tenant_id, req_model, prompt, sf_key, sf_fut)
            if joined is not None:
                for frame in joined:
                    yield frame
                return
    last_exc: Optional[Exception] = None
    sf_fut = rel._single_flight.begin(sf_key)
    try:
        for engine_name in order:
            served_model, engine_code, engine_label = rel.engine_brand(engine_name)
            pump = EngineStream(_limited_engine_deltas(engine_name, prompt, req_model))
            committed = False
            deltas = 0
            accumulated: list[str] = []
            try:
                while True:
                    try:
                        kind, value = await pump.next(rel.STREAM_HEARTBEAT_S)
                    except asyncio.TimeoutError as exc:
                        logger.debug("relay_surface_flow: sse wait timeout, sending keepalive")
                        yield rel.sse_comment("waiting")
                        continue
                    if kind == "delta":
                        committed = True
                        deltas += 1
                        accumulated.append(value)
                        meta = None
                        if deltas == 1:
                            meta = {
                                "channel": "w",
                                "engine": engine_code,
                                "tier": "Turbo",
                                "label": engine_label,
                                "stream": "sse",
                            }
                        yield rel.sse_frame(
                            rel.completion_chunk(
                                chunk_id,
                                model=served_model,
                                content=value,
                                role="assistant" if deltas == 1 else None,
                                meta=meta,
                            )
                        )
                        rel._single_flight.publish(sf_key, value, served_model, meta)  # fan-out
                    elif kind == "done":
                        yield rel.sse_frame(
                            rel.completion_chunk(
                                chunk_id,
                                model=served_model,
                                finish_reason="stop",
                                meta={
                                    "channel": "w",
                                    "engine": engine_code,
                                    "tier": "Turbo",
                                    "label": engine_label,
                                    "delivery": "incremental" if deltas > 1 else "buffered",
                                    "deltas": deltas,
                                },
                            )
                        )
                        # S6 + S2: সম্পূর্ণ উত্তর ক্যাশ ও affinity-তে — শুধু ভালো
                        # উত্তর (refusal নয়)। পরের একই প্রশ্ন: ০ আপস্ট্রিম কল।
                        full = "".join(accumulated)
                        if full.strip() and score_response_quality(full) >= rel._QUALITY_FLOOR:
                            rel._answer_cache.set(tenant_id, req_model, prompt, full, ttl_s=cache_ttl_for(prompt))
                            rel._single_flight.resolve(sf_key, sf_fut, full, True)
                        else:
                            rel._single_flight.resolve(sf_key, sf_fut, None, False, clean=True)  # স্ট্রিম পরিষ্কারে শেষ
                        if (user or "").strip():
                            rel._session_affinity.set("default", (user or "").strip(), engine_name)
                        yield "data: [DONE]\n\n"
                        return
                    else:  # error
                        last_exc = value
                        if committed:
                            rel.logger.warning(f"{engine_name} failed mid-stream: {value}")
                            yield rel.sse_frame(
                                {
                                    "error": {
                                        "message": "relay engine failed mid-stream",
                                        "type": "upstream_error",
                                    }
                                }
                            )
                            yield "data: [DONE]\n\n"
                            return
                        rel.logger.warning(f"{engine_name} produced no first delta ({value}); trying next")
                        break
            finally:
                await pump.aclose()
    finally:
        rel._single_flight.resolve(sf_key, sf_fut, None, False)  # লিডার শেষ (idempotent)

    yield rel.sse_frame(
        {
            "error": {
                "message": f"relay engines unavailable: {last_exc}",
                "type": "upstream_error",
            }
        }
    )
    yield "data: [DONE]\n\n"
