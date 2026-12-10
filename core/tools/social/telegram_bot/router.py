"""FastAPI webhook router for the Telegram bot (verbatim split artifact
of the former single-module telegram_bot.py).

Holds the import-time side effect from the original file —
``router = create_telegram_router(TelegramBotHandler())`` — re-exported
by the package so FastAPI auto-discovery (api/routers.py registry,
``importlib.import_module('tools.social.telegram_bot')`` → ``.router``)
keeps working unchanged.

Wave-1 security fix: /webhook আগে Telegram-এর X-Telegram-Bot-Api-Secret-Token
হেডার কখনোই যাচাই করত না (যেকোনো কলার ভুয়া update ঢুকিয়ে দিতে পারত) এবং
/health বটের আসল identity (get_me) পাবলিকলি ফাঁস করত। এখন secret যাচাই
fail-closed + constant-time, এবং /health শুধু honest configured স্টেট দেয়।
"""

from __future__ import annotations

import asyncio
import hmac

from fastapi import (  # FIX: must be module-level — see below
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
)
from pydantic import BaseModel, Field

from core.api.dependencies import get_current_user_token
from core.config import settings
from core.monitoring.logging_config import logger

from . import linking as link_svc
from .handler import TelegramBotHandler

# FIX (final-test ci-fixes): ``from __future__ import annotations`` এর কারণে endpoint-এর
# ``request: Request`` annotation string ("Request") হয়ে যায়। FastAPI সেটা module globals
# থেকে resolve করে — কিন্তু import টা create_telegram_router()-এর LOCAL scope-এ ছিল,
# ফলে ForwardRef('Request') unresolved থেকে OpenAPI build ক্র্যাশ করত
# (PydanticUserError: TypeAdapter ... not fully defined → /openapi.json 500)।
# তাই Request/APIRouter/Response এখন module-level।

# Telegram স্ট্যান্ডার্ড সিক্রেট হেডার (setWebhook secret_token স্কিম)
_SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"  # nosec B105 - header name constant, not a credential value

# ── FastAPI webhook endpoint helper ──────────────────────────────


class WidgetLinkRequest(BaseModel):
    """Telegram Login Widget payload forwarded from the web settings page."""

    id: int | str = Field(..., description="Telegram user id")
    first_name: str = Field(..., min_length=1, max_length=128)
    auth_date: int | str = Field(..., description="Widget timestamp (unix seconds)")
    hash: str = Field(..., min_length=32, max_length=128)
    last_name: str | None = Field(default=None, max_length=128)
    username: str | None = Field(default=None, max_length=64)
    photo_url: str | None = Field(default=None, max_length=512)


def _link_subject(user: dict) -> str:
    """JWT subject — না থাকলে fail-closed 401 (bypass নয়, dep নিজেই যাচাই করে)।"""
    sub = str(user.get("sub") or "").strip()
    if not sub:
        raise HTTPException(status_code=401, detail="Token subject required")
    return sub


def _widget_bot_token() -> str:
    """Handler-এর একই token bootstrap — সেট না থাকলে honest 503।"""
    import os

    token = str(
        os.environ.get("TELEGRAM_BOT_TOKEN")
        or getattr(settings, "telegram_bot_token", "")
        or ""
    ).strip()
    if not token or token == "mock_token":
        raise HTTPException(
            status_code=503,
            detail="Telegram Login Widget is not configured (TELEGRAM_BOT_TOKEN missing).",
        )
    return token


def create_telegram_router(handler: TelegramBotHandler):
    """Returns a FastAPI router for Telegram webhook endpoint."""
    router = APIRouter(prefix="/telegram", tags=["telegram"])
    _webhook_background_tasks: set[asyncio.Task] = set()

    @router.post("/webhook")
    async def telegram_webhook(request: Request):
        # বাংলা মন্তব্য (Wave-1 security fix): HTTP সীমানায় secret-token যাচাই —
        # internal caller (polling loop সরাসরি handle_update কল করে) অপরিবর্তিত থাকবে।
        # secret কনফিগার না থাকলে n8n/cdc-র মতোই কঠোর fail-closed: কোনো update গ্রহণ নয়।
        secret = settings._get_cached_secret("TELEGRAM_WEBHOOK_SECRET")
        if not secret:
            logger.error(
                "TELEGRAM_WEBHOOK_SECRET is not configured! "
                "Rejecting all Telegram updates under fail-closed policy — "
                "set this env var to enable the endpoint."
            )
            return Response(status_code=401)

        provided = request.headers.get(_SECRET_HEADER, "")
        if not provided or not hmac.compare_digest(
            provided.encode("utf-8"), secret.encode("utf-8")
        ):
            logger.warning(f"Telegram update rejected: missing/invalid {_SECRET_HEADER} header")
            return Response(status_code=401)

        update = await request.json()
        task = asyncio.create_task(handler.handle_update(update))
        _webhook_background_tasks.add(task)
        task.add_done_callback(_webhook_background_tasks.discard)
        return Response(status_code=200)

    @router.get("/health")
    async def telegram_health():
        # বাংলা মন্তব্য (Wave-1 security fix): আগে get_me() দিয়ে বটের আসল identity
        # (username, id, name) পাবলিক এন্ডপয়েন্ট থেকে ফাঁস হত। এখন শুধু সৎ
        # configured/not_configured স্টেট — কোনো bot identity leak নেই।
        configured = handler.configured
        return {
            "status": "ok" if configured else "not_configured",
            "configured": configured,
        }

    # ── #580 slice 1: account linking (Login Widget + /link <code>) ────────
    # Auth: get_current_user_token (JWT) — link কোন অ্যাকাউন্টে যাবে সেটা
    # ওয়েব-সেশন ঠিক করে, widget/code শুধু tg-identity প্রমাণ করে।

    @router.post("/link/code")
    async def telegram_link_code(user: dict = Depends(get_current_user_token)) -> dict:
        """ওয়েব-সেশনের জন্য single-use /link code (TTL 10 মিনিট)।"""
        sub = _link_subject(user)
        try:
            code = await link_svc.mint_link_code(sub)
        except link_svc.LinkingUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        return {"code": code, "expiresIn": link_svc.LINK_CODE_TTL_S}

    @router.get("/link/status")
    async def telegram_link_status(user: dict = Depends(get_current_user_token)) -> dict:
        """বর্তমান অ্যাকাউন্টের Telegram link অবস্থা।"""
        sub = _link_subject(user)
        try:
            tg = await link_svc.read_link(sub)
        except link_svc.LinkingUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        return {
            "linked": bool(tg),
            "telegramUserId": (tg or {}).get("telegram_user_id"),
            "firstName": (tg or {}).get("first_name"),
            "username": (tg or {}).get("username"),
            "linkedAt": (tg or {}).get("linked_at"),
            "via": (tg or {}).get("link_via"),
        }

    @router.post("/link/widget")
    async def telegram_link_widget(
        payload: WidgetLinkRequest, user: dict = Depends(get_current_user_token)
    ) -> dict:
        """Login Widget payload verify করে link লেখে (fail-closed)।"""
        sub = _link_subject(user)
        token = _widget_bot_token()
        identity = link_svc.verify_login_widget(payload.model_dump(), token)
        if identity is None:
            raise HTTPException(
                status_code=400,
                detail="Telegram Login Widget verification failed (invalid or expired signature).",
            )
        identity["via"] = "login_widget"
        try:
            record = await link_svc.write_link(sub, identity)
        except link_svc.LinkingUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        except Exception as exc:  # noqa: BLE001 — honest store failure, no fake success
            logger.error(f"[telegram_link] widget link write failed: {type(exc).__name__}: {exc}")
            raise HTTPException(
                status_code=503, detail="Linking store unavailable; try again."
            )
        return {
            "linked": True,
            "telegramUserId": record["telegram_user_id"],
            "linkedAt": record["linked_at"],
        }

    @router.delete("/link")
    async def telegram_link_unlink(user: dict = Depends(get_current_user_token)) -> dict:
        """বর্তমান অ্যাকাউন্টের Telegram link সরায়।"""
        sub = _link_subject(user)
        try:
            removed = await link_svc.clear_link(sub)
        except link_svc.LinkingUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        return {"linked": False, "removed": removed}

    return router


# Module-level router exported for FastAPI auto-discovery
router = create_telegram_router(TelegramBotHandler())
