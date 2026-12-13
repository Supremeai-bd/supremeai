from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response

# বাংলা: একটি কেন্দ্রীয় require_admin_token import করা হচ্ছে।
# আগে এই module-এ duplicate local function ছিল —
# তার ফলে test এ dependency_overrides কাজ করত না।
from api.routes.admin_dashboard import require_admin_token
from core.configuration.deployment_fallback_defaults import BACKEND_URL_DEFAULT
from core.monitoring.logging_config import logger
from core.services.config_errors import (
    ConfigBackendUnavailable,
    ConfigVersionConflict,
    ConfigWriteError,
    UnknownConfigKey,
)
from core.services.config_service import ConfigService


class _ConfigDBClientWrapper:
    """Seam between the /config routes and the real Supabase wrapper.

    বাংলা: Phase 0 fix — আগে এটা শুধুই test-stub ছিল: ``get_config`` সবসময় None আর
    ``set_config`` কিছুই করত না, এবং প্রোডে কেউ এটাকে আসল client দিয়ে replace করত না।
    ফলে GET /config/{key} সবসময় 404 আর PUT নীরবে ``success`` দিত কিন্তু কিছুই লিখত না।
    এখন এটা lazily ``database.supabase_client.db``-তে delegate করে; backend না থাকলে
    write-এ ``ConfigBackendUnavailable`` (সৎ 503), read-এ None। Tests এখনও
    ``db.get_config`` / ``db.set_config`` monkeypatch করতে পারে।
    """

    def __init__(self):
        # টেস্ট monkeypatch করতে পারে: config_route.db.client
        self.client = None

    @staticmethod
    def _backend():
        try:
            from database.supabase_client import db as supabase_db
        except Exception as exc:  # pragma: no cover - import-time env failure
            logger.warning(f"config_routes: supabase client import failed: {exc}")
            return None
        if supabase_db is None:
            return None
        if getattr(supabase_db, "client", None) or getattr(supabase_db, "service_client", None):
            return supabase_db
        return None

    def get_config(self, key: str):
        backend = self._backend()
        if backend is None:
            return None
        return backend.get_config(key)

    def set_config(
        self,
        key: str,
        value: Any,
        category: str | None = None,
        *,
        actor: str = "system",
        expected_version: int | None = None,
        description: str | None = None,
    ) -> dict:
        backend = self._backend()
        if backend is None:
            raise ConfigBackendUnavailable(
                "Supabase client unavailable — config write cannot be persisted"
            )
        return backend.set_config(
            key,
            value,
            category,
            actor=actor,
            expected_version=expected_version,
            description=description,
        )


db = _ConfigDBClientWrapper()


def _actor_from(admin: Any) -> str:
    """Stable audit identity from the decoded admin token."""
    if isinstance(admin, dict):
        for field in ("email", "sub", "uid", "user_id"):
            if admin.get(field):
                return str(admin[field])
        return "admin"
    return str(admin) if admin else "admin"


router = APIRouter(prefix="/config", tags=["Global Config"])


@router.get("/public")
async def get_public_config(response: Response):
    """
    পাবলিক কনфিগ ডেটা সরাসরি ব্রাউজার এবং CDN (Cloudflare/Vercel) এ ক্যাশ করবে,
    যাতে প্রতিবার ব্যাকএন্ড সার্ভারে হিট না আসে।
    """
    config_data = {
        "ENV": "production",
        # বাংলা মন্তব্য: সঠিক প্রাইমারি প্রোডাকশন ব্যাকএন্ড ইউআরএল সেট করা হলো
        "BACKEND_URL": BACKEND_URL_DEFAULT,
        "FEATURES": {
            "morphic_rewrite": True,
            "sandbox_v2": True,
            "background_tasks_enabled": True,
        },
    }

    # 🛡️ Edge Caching Enforcer (১ ঘণ্টা ব্রাউজার / ২৪ ঘণ্টা শেয়ার্ড CDN ক্যাশ)
    response.headers["Cache-Control"] = "public, max-age=3600, s-maxage=86400"
    return config_data


@router.get("/validation-report")
async def get_config_validation_report(admin: str = Depends(require_admin_token)):
    """specs/001 close-out: বর্তমান env-এর সৎ configuration truth (admin-only).

    বাংলা: MASTER_PLAN Phase 1 — required env vars, ফরম্যাট, ও CORS unification
    status এক কলে জানায়। কোনো ভুয়া 'ok' নেই — সমস্যা থাকলে status=error + fix
    suggestion যায় (No Silent Failure)। রুটের আগে ডিক্লেয়ার করা বাধ্যতামূলক,
    নইলে /{key} পাথ এটাকে গিলে ফেলে।
    """
    from core.configuration.config_validation import build_config_validation_report

    return build_config_validation_report().model_dump()


# বাংলা মন্তব্য: অ্যাডমিন ট্রাস্টেড এক্সেস কন্ট্রোলের মাধ্যমে নির্দিষ্ট কনফিগ কি রিড করার এন্ডপয়েন্ট।
@router.get("/{key}")
async def get_config_by_key(key: str, admin: str = Depends(require_admin_token)):
    val = db.get_config(key)
    if val is None:
        raise HTTPException(status_code=404, detail="Config key not found")
    return {"key": key, "value": val}


# বাংলা মন্তব্য: অ্যাডমিন ট্রাস্টেড এক্সেস কন্ট্রোলের মাধ্যমে নির্দিষ্ট কনফিগ কি আপডেট করার এন্ডপয়েন্ট।
# Phase 0 hardening: registry validation (unknown key → 422, fail closed) → atomic RPC
# (version bump + config_audit row) → Redis/L3 invalidation। ``expected_version`` দিলে
# optimistic concurrency — অন্য কেউ মাঝে লিখে থাকলে 409।
@router.put("/{key}")
async def update_config_by_key(
    key: str,
    value: Any = Body(...),
    expected_version: Annotated[int | None, Query(ge=0)] = None,
    admin: Any = Depends(require_admin_token),
):
    try:
        validated = ConfigService.validate_for_write(key, value)
    except UnknownConfigKey as exc:
        raise HTTPException(status_code=422, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        result = await ConfigService.set_config(
            key,
            validated,
            actor=_actor_from(admin),
            expected_version=expected_version,
            writer=db.set_config,
        )
    except ConfigVersionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ConfigBackendUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ConfigWriteError as exc:
        logger.error(f"config write failed for {key}: {exc}")
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "status": "success",
        "key": key,
        "version": result.get("version"),
        "previous_version": result.get("previous_version"),
    }
