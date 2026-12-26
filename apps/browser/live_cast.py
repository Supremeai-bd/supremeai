"""
browser/live_cast.py — Live Remote Browser MVP (#1997): CDP screencast +
input forwarding over one authenticated WebSocket.

Why this exists (spec): the fetch-proxy HTML path (``browser-proxy``) cannot
render modern sites (X-Frame-Options/frame-ancestors, relative asset paths,
SameSite/OAuth/CORS, WAF bot challenges). Pixel streaming of a REAL Chromium
page — Gemini-Remote-Browser style — sidesteps all of it, and CDP
``Page.startScreencast`` is event-driven: when pixels do not change, no frame
is produced, so bandwidth on a constrained (BD) link stays near zero.

Protocol (browser ⇄ this socket, JSON):
  server → client  {"type":"ready","width":W,"height":H,"format":"jpeg"}
                    {"type":"frame","data":"<base64 jpeg>","metadata":{...}}
                    {"type":"input_ack","action":A,"result":{...}}
                    {"type":"pong"} / {"type":"error","message":...}
  client → server  {"type":"input","action":click|mousemove|wheel|keydown|
                                   type|navigate|back|forward,"data":{...}}
                    {"type":"release"}   ← "Hand back to AI"
                    {"type":"ping"}

Coordinate scaling (spec): the canvas element is usually narrower than the
frame, so the client may send its display extents (``vw``/``vh``) and the
server maps to frame space with the spec's formula
``real = click * (1280 / canvasWidth)``. Without ``vw``/``vh`` the incoming
coordinates are treated as already frame-space.

Security contract (spec, mandatory):
  * no connection without a signed short-lived token (``live_token`` module,
    gateway/keygen pattern) — verified BEFORE ``websocket.accept()``;
  * ``Origin`` must be present AND on the ``BROWSER_LIVE_ALLOWED_ORIGINS``
    allowlist (fail-closed: empty allowlist denies every browser origin);
  * CDP never touches a network port — ``context.new_cdp_session`` is
    in-process, so no debugging port is ever exposed;
  * screencast starts only after both checks pass; input goes only to the
    page bound to the token's session id.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
from typing import Any, Callable

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

_RELAY_TASKS: set[asyncio.Task] = set()

try:
    from live_token import verify_live_token  # flat layout (Dockerfile COPY *.py)
    from set_of_marks import build_marks, extract_interactive_elements, overlay_payload
except ImportError:
    from browser.live_token import verify_live_token  # monorepo
    from browser.set_of_marks import build_marks, extract_interactive_elements, overlay_payload  # monorepo package layout

logger = logging.getLogger("supremeai.browser.live_cast")

router = APIRouter()

# Spec-fixed screencast parameters (jpeg q65, 1280x720, every frame).
FRAME_WIDTH = 1280
FRAME_HEIGHT = 720
JPEG_QUALITY = 65
EVERY_NTH_FRAME = 1

# Local session registry: session_id -> Playwright page. The production
# resolver prefers core's canonical session store (#2253) and falls back to
# this registry (satellite wiring + unit tests inject pages here).
_live_sessions: dict[str, Any] = {}


def register_live_session(session_id: str, page: Any) -> None:
    """Bind a page to a session id for the local resolver."""
    _live_sessions[session_id] = page


def unregister_live_session(session_id: str) -> None:
    _live_sessions.pop(session_id, None)


def _allowed_origins() -> frozenset[str]:
    """Parsed ``BROWSER_LIVE_ALLOWED_ORIGINS`` (comma-separated)."""
    raw = os.getenv("BROWSER_LIVE_ALLOWED_ORIGINS")
    if raw is None:
        raw = "https://supremeai-studio.pages.dev"
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


async def _resolve_page(session_id: str) -> Any | None:
    """Resolve the live page: canonical core store first, local registry next.

    The core lookup is the same privileged path the admin takeover WS uses
    (``get_for_admin``): the short-lived token was minted only after the
    issuance side authenticated the caller against their own sessions, so the
    socket itself carries the freshness + session-binding proof. Any failure
    (core absent in the flat relay image, unknown id, store error) falls
    through to the local registry and finally None — never raises.
    """
    try:
        from core.tools.browser.session_manager import session_manager

        session = await session_manager.get_for_admin(session_id)
        page = getattr(session, "page", None)
        if page is not None:
            return page
    except Exception as exc:  # noqa: BLE001 — resolver must never break the socket
        logger.debug("core session lookup for %s fell through: %s", session_id, exc)
    return _live_sessions.get(session_id)


def scale_point(
    x: float,
    y: float,
    vw: float | None,
    vh: float | None,
    frame_w: int = FRAME_WIDTH,
    frame_h: int = FRAME_HEIGHT,
) -> tuple[float, float]:
    """Canvas → frame coordinate mapping (spec formula).

    ``realX = clickX * (frameWidth / canvasWidth)`` — applied only when the
    client actually reports its display extents; otherwise coordinates are
    already frame-space and pass through untouched.
    """
    try:
        sx = frame_w / float(vw) if vw and float(vw) > 0 else 1.0
        sy = frame_h / float(vh) if vh and float(vh) > 0 else 1.0
    except (TypeError, ValueError) as exc:
        logger.debug("live_cast: scale point parse failed, defaulting to 1.0")
        sx = sy = 1.0
    return float(x) * sx, float(y) * sy


async def dispatch_input(page: Any, action: str, data: dict[str, Any]) -> dict[str, Any]:
    """Map one input message onto the Playwright page (spec item 2).

    Pure mapping: unit-testable against recorder doubles, no CDP involved.
    """
    data = data or {}
    vw, vh = data.get("vw"), data.get("vh")

    if action == "click":
        x, y = scale_point(data.get("x", 0), data.get("y", 0), vw, vh)
        await page.mouse.click(
            x,
            y,
            button=data.get("button", "left"),
            click_count=int(data.get("click_count", 1)),
            delay=int(data.get("delay", 0)),
        )
        return {"action": "click", "x": x, "y": y}

    if action == "mousemove":
        x, y = scale_point(data.get("x", 0), data.get("y", 0), vw, vh)
        await page.mouse.move(x, y)
        return {"action": "mousemove", "x": x, "y": y}

    if action == "wheel":
        await page.mouse.wheel(float(data.get("delta_x", 0)), float(data.get("delta_y", 0)))
        return {"action": "wheel"}

    if action == "keydown":
        key = str(data.get("key", ""))
        if not key:
            return {"action": "keydown", "status": "error", "error": "key is required"}
        await page.keyboard.press(key)
        # বাংলা (#2063): চাপা কী-এর নাম ফেরত দেওয়া হয় না। এই socket দিয়ে দূরের
        # ব্রাউজারে পাসওয়ার্ড/OTP লেখা হয়, আর acknowledgement শেষে log-এ যায় —
        # KeyError-এর পেলোডে আসল অক্ষর ঢুকে পড়ত (CodeQL py/clear-text-logging)।
        return {"action": "keydown", "pressed": True}

    if action == "type":
        text = str(data.get("text", ""))
        await page.keyboard.type(text, delay=int(data.get("delay", 0)))
        return {"action": "type", "chars": len(text)}

    if action == "navigate":
        url = str(data.get("url", ""))
        if not url:
            return {"action": "navigate", "status": "error", "error": "url is required"}
        # User-driven navigation inside the owner's own session: no SSRF
        # gate here (localhost is a legitimate browsing target); the token
        # already proves the caller controls this session.
        await page.goto(url, wait_until=data.get("wait_until", "domcontentloaded"))
        return {"action": "navigate", "url": url}

    if action == "back":
        await page.go_back()
        return {"action": "back"}

    if action == "forward":
        await page.go_forward()
        return {"action": "forward"}

    return {"action": action, "status": "error", "error": f"unknown action {action!r}"}


async def start_screencast(cdp: Any) -> dict[str, Any]:
    """Enable the page domain and start the spec's screencast stream."""
    await cdp.send("Page.enable")
    params = {
        "format": "jpeg",
        "quality": JPEG_QUALITY,
        "maxWidth": FRAME_WIDTH,
        "maxHeight": FRAME_HEIGHT,
        "everyNthFrame": EVERY_NTH_FRAME,
    }
    await cdp.send("Page.startScreencast", params)
    return params


def _positive_dimension(value: Any, fallback: int) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        logger.debug("live_cast: invalid dimension, using fallback")
        return float(fallback)
    return parsed if math.isfinite(parsed) and parsed > 0 else float(fallback)


def scale_marks_to_frame(
    marks: list[dict[str, Any]], viewport_size: Any
) -> list[dict[str, Any]]:
    """Map CSS viewport boxes into the fixed 1280x720 canvas coordinate space."""
    size = viewport_size if isinstance(viewport_size, dict) else {}
    scale_x = FRAME_WIDTH / _positive_dimension(size.get("width"), FRAME_WIDTH)
    scale_y = FRAME_HEIGHT / _positive_dimension(size.get("height"), FRAME_HEIGHT)
    scaled: list[dict[str, Any]] = []
    for mark in marks:
        try:
            x, y, width, height = (
                float(mark[key]) for key in ("x", "y", "width", "height")
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.debug("live_cast: mark transform failed, skipping mark")
            continue
        if not all(math.isfinite(value) for value in (x, y, width, height)):
            continue
        left = max(0.0, x * scale_x)
        top = max(0.0, y * scale_y)
        right = min(float(FRAME_WIDTH), (x + width) * scale_x)
        bottom = min(float(FRAME_HEIGHT), (y + height) * scale_y)
        if right <= left or bottom <= top:
            continue
        scaled.append(
            {
                **mark,
                "x": round(left, 1),
                "y": round(top, 1),
                "width": round(right - left, 1),
                "height": round(bottom - top, 1),
            }
        )
    return scaled


async def live_marks_payload(page: Any) -> dict[str, Any]:
    """Build a page's numbered interactive-element overlay for the current frame."""
    elements = await extract_interactive_elements(page)
    marks = scale_marks_to_frame(
        build_marks(elements), getattr(page, "viewport_size", None)
    )
    return overlay_payload(marks, frame_width=FRAME_WIDTH, frame_height=FRAME_HEIGHT)


async def stop_screencast(cdp: Any) -> None:
    """Best-effort stop; never raises during teardown."""
    try:
        await cdp.send("Page.stopScreencast")
    except Exception as exc:  # noqa: BLE001 — teardown is best-effort
        logger.debug("stopScreencast suppressed: %s", exc)


def make_frame_forwarder(
    cdp: Any, websocket: WebSocket
) -> Callable[[dict[str, Any], Any], None]:
    """CDP ``Page.screencastFrame`` handler: relay base64 frame + ack it.

    Playwright dispatches CDP callbacks synchronously, so the async relay is
    scheduled as a task on the socket's event loop; the ack is mandatory
    (CDP stops producing frames without it — flow control).
    """

    def _on_frame(params: dict[str, Any], cdp_session_id: Any = None) -> None:
        # Patchright/Playwright emit only params; CDP supplies sessionId inside
        # that object. Keep the optional second argument for recorder doubles.
        if cdp_session_id is None:
            cdp_session_id = params.get("sessionId", params.get("session_id"))
        async def _relay() -> None:
            try:
                await websocket.send_json(
                    {
                        "type": "frame",
                        "data": params.get("data"),
                        "metadata": params.get("metadata") or {},
                        "cdp_session_id": cdp_session_id,
                    }
                )
                await cdp.send(
                    "Page.screencastFrameAck", {"sessionId": cdp_session_id}
                )
            except Exception as exc:  # noqa: BLE001 — client may have gone
                logger.debug("frame relay suppressed: %s", exc)

        _relay_task = asyncio.create_task(_relay())
        _RELAY_TASKS.add(_relay_task)
        _relay_task.add_done_callback(_RELAY_TASKS.discard)

    return _on_frame


async def _send_error(websocket: WebSocket, message: str) -> None:
    try:
        await websocket.send_json({"type": "error", "message": message})
    except Exception:  # noqa: BLE001 — socket may already be gone
        logger.debug("live_cast: error frame undeliverable (socket already closed)")


async def _send_marks(websocket: WebSocket, page: Any) -> None:
    try:
        await websocket.send_json(await live_marks_payload(page))
    except Exception as exc:  # noqa: BLE001 — socket/page may have gone away
        logger.debug("live cast marks relay suppressed (%s)", type(exc).__name__)


@router.websocket("/ws/sessions/{session_id}")
async def live_session_websocket(websocket: WebSocket, session_id: str) -> None:
    """Authenticated live screencast socket for ONE browser session."""
    # -- gate 1: Origin (fail-closed, before the handshake completes) -------
    origin = (websocket.headers.get("origin") or "").strip()
    allowed = _allowed_origins()
    if not origin or origin not in allowed:
        logger.warning(
            "live cast rejected: origin %r not on allowlist (%d entries)",
            origin or "<missing>",
            len(allowed),
        )
        await websocket.close(code=1008)
        return

    # -- gate 2: signed short-lived token (before accept — spec) ------------
    token = websocket.query_params.get("token")
    if not verify_live_token(token, session_id):
        logger.warning("live cast rejected: invalid token for session %s", session_id)
        await websocket.close(code=1008)
        return

    await websocket.accept()

    page = await _resolve_page(session_id)
    if page is None:
        logger.warning("live cast: session %s has no resolvable page", session_id)
        await websocket.close(code=5003, reason="Browser session not found or expired")
        return

    try:
        cdp = await page.context.new_cdp_session(page)
    except Exception as exc:  # noqa: BLE001 — honest close, no stack leak
        logger.error("live cast: CDP session failed for %s (%s)", session_id, type(exc).__name__)
        await _send_error(websocket, "CDP session unavailable")
        await websocket.close(code=5003, reason="Cannot open CDP session")
        return

    try:
        await start_screencast(cdp)
        cdp.on("Page.screencastFrame", make_frame_forwarder(cdp, websocket))
        await websocket.send_json(
            {
                "type": "ready",
                "width": FRAME_WIDTH,
                "height": FRAME_HEIGHT,
                "format": "jpeg",
            }
        )
        await _send_marks(websocket, page)

        while True:
            try:
                message = await websocket.receive_json()
            except WebSocketDisconnect:
                raise
            except Exception as exc:  # noqa: BLE001 — malformed frame from client
                logger.debug("live_cast: malformed client frame, sending error")
                await _send_error(websocket, "invalid message: expected JSON object")
                continue

            msg_type = message.get("type")
            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})
                continue

            if msg_type == "release":
                # "Hand back to AI" — stop streaming and close cleanly.
                await websocket.send_json({"type": "released"})
                break

            if msg_type == "input":
                action = str(message.get("action") or "")
                try:
                    result = await dispatch_input(
                        page, action, message.get("data") or {}
                    )
                except Exception as exc:  # noqa: BLE001 — page-level failure
                    logger.debug("live_cast: frame action failed: exc")
                    result = {
                        "action": action,
                        "status": "error",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                await websocket.send_json(
                    {"type": "input_ack", "action": action, "result": result}
                )
                if action in {"click", "type", "keydown", "navigate", "back", "forward", "wheel"}:
                    await _send_marks(websocket, page)
                continue

            await _send_error(websocket, f"unknown message type {msg_type!r}")

    except WebSocketDisconnect:
        logger.info("live cast: client disconnected from session %s", session_id)
    except Exception as exc:  # noqa: BLE001 — socket must never crash the app
        # বাংলা (#2063): শুধু exception-এর শ্রেণি লগ করি, বার্তা নয় — `KeyError`-এর
        # স্ট্রিং-এ চাপা কী-ই থাকে (পাসওয়ার্ডের অক্ষরও হতে পারে)। Stack trace বা
        # payload log-এ গেলে keystroke-সensitive ডেটা clear text-এ পড়ে।
        logger.error(
            "live cast: session %s socket error (%s)", session_id, type(exc).__name__
        )
        await _send_error(websocket, "internal stream error")
    finally:
        await stop_screencast(cdp)
        if websocket.client_state.name != "DISCONNECTED":
            await websocket.close()
