import asyncio
import base64
import json
import os
import secrets
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import (
    APIRouter,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)

try:
    from playwright.async_api import Page
except ImportError:
    # বাংলা মন্তব্য (DEP-AUDIT): playwright এখন optional `browser` group-এ।
    # Core image-এ না থাকলে module import ক্র্যাশ না করে Any-তে fallback হয়
    # (রানটাইমে annotation evaluation-safe, isinstance-ও ভাঙে না)।
    Page = Any  # type: ignore[assignment,misc]

try:
    from PIL import Image
except ImportError:
    Image: Any = None  # type: ignore
from pydantic import BaseModel

from core.monitoring.logging_config import logger

router = APIRouter()

# Store active screencast streams
active_screencasts: dict[str, dict] = {}


class ScreencastStreamer:
    """
    ✅ REAL Screencast Streaming - Per Master Plan Pillar 6
    Captures Playwright page frames and streams via WebSocket
    """

    def __init__(self, page: Page, websocket: WebSocket):
        self.page = page
        self.websocket = websocket
        self.is_streaming = False
        self.fps = 10  # Target frames per second
        self.quality = 80  # JPEG quality (1-100)
        self.last_frame_hash = None
        self.frame_count = 0

    async def start_stream(self):
        """Start capturing and streaming frames"""
        self.is_streaming = True

        try:
            while self.is_streaming:
                frame_start = asyncio.get_running_loop().time()

                # Capture screenshot from Playwright
                screenshot_bytes = await self.page.screenshot(
                    full_page=False, type="jpeg", quality=self.quality
                )

                # ✅ Delta compression: Only send if frame changed
                frame_hash = hash(screenshot_bytes)

                if frame_hash != self.last_frame_hash:
                    # Encode to base64 for JSON transport
                    b64_frame = base64.b64encode(screenshot_bytes).decode("utf-8")

                    # Send frame via WebSocket
                    await self.websocket.send_json(
                        {
                            "channel": "screencast",
                            "type": "frame",
                            "data": b64_frame,
                            "timestamp": asyncio.get_running_loop().time(),
                            "frame_number": self.frame_count,
                            "encoding": "jpeg",
                            "fps": self.fps,
                        }
                    )

                    self.last_frame_hash = frame_hash
                    self.frame_count += 1
                else:
                    # Send keepalive for unchanged frames
                    await self.websocket.send_json(
                        {
                            "channel": "screencast",
                            "type": "keepalive",
                            "frame_number": self.frame_count,
                        }
                    )

                # Frame rate throttling
                frame_time = asyncio.get_running_loop().time() - frame_start
                target_frame_time = 1.0 / self.fps
                if frame_time < target_frame_time:
                    await asyncio.sleep(target_frame_time - frame_time)

        except WebSocketDisconnect:
            from core.monitoring.logging_config import logger

            logger.info("Screencast client disconnected")
        except Exception as e:
            from core.monitoring.logging_config import logger

            logger.info(f"Screencast error: {e}")
            await self.websocket.send_json(
                {
                    "channel": "screencast",
                    "type": "error",
                    "message": str(e),
                }
            )
        finally:
            self.is_streaming = False

    async def stop_stream(self):
        """Stop streaming frames"""
        self.is_streaming = False

    async def handle_input(self, action: str, data: dict):
        """
        ✅ Handle mouse/keyboard input from human operator
        Routes CDP Input.dispatch commands to Playwright
        """
        if action == "mouse.move":
            await self.page.mouse.move(data["x"], data["y"])

        elif action == "mouse.click":
            await self.page.mouse.click(data["x"], data["y"], delay=data.get("delay", 50))

        elif action == "mouse.down":
            await self.page.mouse.down(button=data.get("button", "left"))

        elif action == "mouse.up":
            await self.page.mouse.up(button=data.get("button", "left"))

        elif action == "mouse.wheel":
            await self.page.mouse.wheel(data["delta_x"], data["delta_y"])

        elif action == "keyboard.press":
            await self.page.keyboard.press(data["key"])

        elif action == "keyboard.type":
            await self.page.keyboard.type(data["text"], delay=data.get("delay", 20))

        elif action == "return_control":
            # Human done, hand back to AI
            await self.stop_stream()
            return {"status": "control_returned"}

        return {"status": "input_processed"}


# বাংলা মন্তব্য: TakeoverRequest — HTTP endpoint এর জন্য Pydantic model
class TakeoverRequest(BaseModel):
    session_id: str


def _require_admin(request: Request) -> dict:
    """Admin role enforcement — fail-closed."""
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin role required for session takeover")
    return user


async def request_takeover(payload: TakeoverRequest, request: Request) -> dict:
    """HTTP endpoint: Admin requests a session-bound, short-lived takeover token."""
    # বাংলা মন্তব্য: Admin validation fail-closed
    user = _require_admin(request)
    try:
        client = await _redis_client()
    except Exception as exc:
        logger.warning("Shared takeover store unavailable (%s)", type(exc).__name__)
        client = None
    if client is None:
        # বাংলা মন্তব্য: env-var fallback-এ TTL/revocation নেই; সফল issuance বলে ভান নয়।
        raise HTTPException(
            status_code=503,
            detail="Session takeover unavailable; shared token store is unavailable",
        )

    token = f"tok_{secrets.token_urlsafe(32)}"
    token_data = json.dumps(
        {
            "session_id": payload.session_id,
            "created_at": datetime.now(UTC).isoformat(),
            "created_by": user.get("sub", "unknown"),
        }
    )
    try:
        stored = await client.set(f"takeover_token:{token}", token_data, ex=300)
    except Exception as exc:
        logger.warning("Failed to persist takeover token (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Session takeover unavailable; token storage failed",
        ) from exc
    if not stored:
        raise HTTPException(
            status_code=503,
            detail="Session takeover unavailable; token storage failed",
        )

    logger.info(f"Takeover token created for session {payload.session_id}")
    return {
        "token": token,
        "session_id": payload.session_id,
        "expires_in": 300,  # 5 মিনিট TTL
    }


async def release_takeover(session_id: str, request: Request) -> dict:
    """HTTP endpoint: Admin releases a session takeover."""
    _require_admin(request)

    # বাংলা মন্তব্য: Redis থেকে session-এর সব takeover token মুছে দাও; failure হলে success বলো না।
    try:
        client = await _redis_client()
        if client is None:
            raise HTTPException(
                status_code=503,
                detail="Session takeover unavailable; shared token store is unavailable",
            )
        # বাংলা মন্তব্য: session_id দিয়ে সব token খুঁজে মুছে দাও (অন্য session অক্ষত থাকবে)।
        async for key in client.scan_iter(match="takeover_token:*"):
            token_data = await client.get(key)
            if token_data:
                data = json.loads(token_data)
                if data.get("session_id") == session_id:
                    await client.delete(key)
                    logger.info(f"Deleted takeover token for session {session_id}")
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Failed to revoke takeover tokens (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Session takeover token revocation failed",
        ) from exc

    return {"status": "released", "session_id": session_id}


def get_takeover_status(session_id: str, request: Request) -> dict:
    """HTTP endpoint: Get current takeover status for a session."""
    _require_admin(request)
    # বাংলা মন্তব্য: Redis check synchronous wrapper — real impl async
    try:
        import asyncio as _asyncio

        loop = _asyncio.new_event_loop()
        data = loop.run_until_complete(_get_status_from_redis(session_id))
        loop.close()
    except Exception:
        data = None
    if data:
        return {"status": "active", "session_id": session_id, "data": data}
    return {"status": "inactive", "session_id": session_id}


async def _get_status_from_redis(session_id: str) -> dict | None:
    """Redis থেকে session status নিয়ে আসা।"""
    try:
        client = await _redis_client()
        if client is None:
            return None
        raw = await client.get(f"takeover_session:{session_id}")
        if raw:
            return json.loads(raw) if isinstance(raw, str | bytes) else raw
    except Exception as e:
        logger.debug(f"Redis status check failed: {e}")
    return None


# গ্যাপ ফিক্স (Security/Anti-Silent-Failure):
# ১. Issued takeover token অবশ্যই TTL-সহ shared Redis-এ থাকতে হবে; production-এ
#    ALLOWED_TAKEOVER_TOKENS fallback বন্ধ; static allowlist কেবল explicit dev/test-এ চালু।
#    Redis record-এর session_id path session-এর সঙ্গে মিলে গেলে তবেই single-use consumption হবে।
# ২. mock_screencast_emitter() আগে *সব* environment-এ (production সহ) একটি স্ট্যাটিক কালো ফ্রেম
#    "লাইভ স্ট্রিম" হিসেবে পাঠাত — একজন অ্যাডমিন সন্দেহভাজন কম্প্রোমাইজড ডিভাইসে JIT session
#    takeover করার সময় ভুলভাবে ভাবতে পারতেন তিনি রিয়েল স্ক্রিন দেখছেন। এখন এটি শুধু non-production
#    এ ডেভ/স্ট্রেস-টেস্ট মোডে চলে; production-এ honest "unavailable" স্ট্যাটাস পাঠিয়ে বন্ধ হয়ে যায়,
#    আর কেন্দ্রীয় error bus-এ রিপোর্ট করে (self-healing পর্যবেক্ষণযোগ্যতার জন্য)।


async def _redis_client():
    """Return the shared Redis client used to issue, revoke, and consume takeover tokens."""
    try:
        import redis.asyncio as aioredis  # type: ignore[import-untyped]

        from core.config import settings as app_settings

        redis_url = (
            getattr(app_settings, "redis_url", None)
            or os.getenv("REDIS_URL")
            or os.getenv("UPSTASH_REDIS_URL")
        )
        if not redis_url:
            return None
        return aioredis.from_url(redis_url, decode_responses=True)
    except Exception as exc:
        logger.debug("Shared Redis unavailable for takeover tokens (%s)", type(exc).__name__)
        return None


async def verify_takeover_token(token: str, session_id: str | None = None) -> bool:
    """Validate and single-use consume a takeover token for its issued session."""
    if (
        not isinstance(token, str)
        or not token.startswith("tok_")
        or not isinstance(session_id, str)
        or not session_id
    ):
        return False

    allowlist_enabled = _is_development_or_test()
    try:
        client = await _redis_client()
    except Exception as exc:
        logger.warning("Shared takeover store unavailable (%s)", type(exc).__name__)
        client = None

    token_key = f"takeover_token:{token}"
    used_key = f"takeover_used:{token}"

    if client is None:
        # বাংলা মন্তব্য: static allowlist শুধু development/test-এর স্পষ্ট fallback।
        if not allowlist_enabled:
            logger.warning("Takeover rejected: shared token store unavailable outside dev/test")
            return False
        valid_tokens = os.environ.get("ALLOWED_TAKEOVER_TOKENS", "").split(",")
        if token not in valid_tokens:
            logger.warning(f"Unauthorized takeover attempt with token: {token[:10]}...")
            return False
        logger.info(f"Takeover token verified from dev/test allowlist: {token[:10]}...")
        return True

    try:
        stored_data = await client.get(token_key)
    except Exception as exc:
        logger.warning("Redis token lookup failed (%s)", type(exc).__name__)
        return False

    if not stored_data:
        # বাংলা মন্তব্য: dev/test ছাড়া Redis miss কখনো static env allowlist-এ fallback নয়।
        if not allowlist_enabled:
            logger.warning("Takeover rejected: token is not present in the shared store")
            return False
        valid_tokens = os.environ.get("ALLOWED_TAKEOVER_TOKENS", "").split(",")
        if token not in valid_tokens:
            logger.warning(f"Unauthorized takeover attempt with token: {token[:10]}...")
            return False
        # Shared Redis available হলে dev/test allowlist token-ও একবারই ব্যবহারযোগ্য।
        try:
            consumed = await client.set(used_key, "1", nx=True, ex=300)
        except Exception as exc:
            logger.warning("Failed to consume dev/test allowlist token (%s)", type(exc).__name__)
            return False
        if not consumed:
            logger.warning(f"Replay attempt detected for takeover token: {token[:10]}...")
            return False
        logger.info(f"Takeover token verified from dev/test allowlist: {token[:10]}...")
        return True

    try:
        token_data = (
            json.loads(stored_data)
            if isinstance(stored_data, str | bytes | bytearray)
            else stored_data
        )
    except (TypeError, ValueError, UnicodeDecodeError) as exc:
        logger.warning("Stored takeover token record is invalid (%s)", type(exc).__name__)
        return False
    if not isinstance(token_data, dict) or token_data.get("session_id") != session_id:
        # বাংলা মন্তব্য: ভুল session-এর চেষ্টা token consume করবে না।
        logger.warning("Takeover token rejected for a different or invalid session")
        return False

    try:
        # বাংলা (রিভিউ-ফিক্স, burn-window): আগে SETNX(replay guard)→DELETE দুই-ধাপে
        # চলত — মাঝে fail হলে টোকেন সফলও হত না, আবার চিরতরে burn-ও হয়ে যেত।
        # এখন DELETE-ই প্রথম ধাপ: Redis-এর atomic ডেলিট এক-কলার claim নিশ্চিত করে
        # (deleted=1 ⇒ ঠিক এই কলারই টোকেনের মালিক; এরপরের ধাপ audit-marker মাত্র)।
        # Session-mismatch যাচাই আগেই non-destructive GET-এ হয়ে গেছে — ভুল session
        # টোকেন burn করে না (আগের সিকিউরিটি-প্রপার্টি অক্ষত)।
        deleted = await client.delete(token_key)
        if not deleted:
            logger.warning("Takeover token absent or already consumed")
            return False
        await client.set(used_key, "1", nx=True, ex=300)
    except Exception as exc:
        logger.warning("Failed to consume takeover token (%s)", type(exc).__name__)
        return False

    logger.info(f"Takeover token verified and consumed from Redis: {token[:10]}...")
    return True


def _is_production() -> bool:
    return os.environ.get("SUPREMEAI_ENV", "").lower() == "production"


def _is_development_or_test() -> bool:
    """Allow static tokens only when every configured runtime env is dev/test."""
    runtime_envs = {
        os.environ[name].strip().lower()
        for name in ("SUPREMEAI_ENV", "ENV", "RENDER_ENV")
        if os.environ.get(name, "").strip()
    }
    allowed_envs = {"dev", "development", "local", "test", "testing"}
    return bool(runtime_envs) and runtime_envs <= allowed_envs


@router.websocket("/ws/session/{session_id}/takeover")
async def takeover_session_websocket(websocket: WebSocket, session_id: str):
    """
    Ephemeral WebSocket gateway for Sandbox Viewport takeover.
    Validates token, streams CDP frames to client, and receives mouse/keyboard events.
    Mounts ONLY when control_mode == 'human'.
    """
    await websocket.accept()

    # First-message authentication
    try:
        auth_msg = await websocket.receive_json()
        token = auth_msg.get("token")
        if auth_msg.get("type") != "auth" or not token:
            await websocket.send_json({"error": "Authentication required as first message"})
            await websocket.close(code=1008)
            return
    except Exception:
        await websocket.close(code=1008)
        return

    if not await verify_takeover_token(token, session_id):
        await websocket.send_json({"error": "Invalid, expired, or already-used takeover token"})
        await websocket.close(code=1008)
        return

    logger.info(f"WebSocket takeover initiated for session {session_id}")

    # ✅ Resolve the Playwright page via the canonical session manager (#2253).
    # The previous code called PlaywrightBrowserAgent.get_or_create_session(),
    # a method that never existed on that class — every takeover died with an
    # unhandled AttributeError at this exact line. The canonical,
    # lifespan-owned session store is core/browser_session_manager.py; HITL
    # takeover uses the privileged admin lookup (the takeover token above has
    # already authenticated the admin, who is by definition not the session's
    # original owner).
    try:
        from core.tools.browser.session_manager import session_manager

        session = await session_manager.get_for_admin(session_id)
    except KeyError:
        await websocket.close(code=5003, reason="Browser session not found or expired")
        return
    except Exception as e:
        logger.error(f"Takeover session resolution failed for {session_id}: {e}")
        await websocket.close(code=5003, reason="Cannot resolve browser session")
        return

    page = session.page

    if not page:
        await websocket.close(code=5003, reason="Cannot create browser session")
        return

    # ✅ REAL screencast streaming
    streamer = ScreencastStreamer(page, websocket)

    # Start streaming in background
    stream_task = asyncio.create_task(streamer.start_stream())
    active_screencasts[session_id] = {"streamer": streamer, "task": stream_task}

    start_time = time.monotonic()
    try:
        while True:
            data = await websocket.receive_json()

            action = data.get("action") or data.get("method")
            if not action:
                continue

            # Route input actions to streamer
            result = await streamer.handle_input(action, data.get("data", {}))

            if result.get("status") == "control_returned":
                logger.info(f"Session {session_id} returned control to agent.")
                break

            # Confirm input received
            await websocket.send_json(
                {
                    "channel": "input_ack",
                    "action": action,
                    "result": result,
                }
            )

    except WebSocketDisconnect:
        logger.info(f"WebSocket takeover disconnected for session {session_id}")
    except Exception as e:
        logger.error(f"WebSocket takeover error: {e}")
    finally:
        if "stream_task" in locals():
            stream_task.cancel()
            await streamer.stop_stream()

        if session_id in active_screencasts:
            del active_screencasts[session_id]

        if websocket.client_state.name != "DISCONNECTED":
            await websocket.close()
        logger.debug(f"Takeover session {session_id} lasted {time.monotonic() - start_time:.1f}s")
