"""
Onboarding API — POST /api/onboarding/complete
Validates user's initial setup: API keys, preferred model, first chat confirmation.
"""

from __future__ import annotations

import asyncio
import os
import pathlib
import time
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from core.http_client import get_shared_async_client
from core.monitoring.logging_config import logger

router = APIRouter(prefix="/onboarding", tags=["onboarding"])

SUPPORTED_PROVIDERS = {
    "openai": "https://api.openai.com/v1/models",
    "openrouter": "https://openrouter.ai/api/v1/models",
    "gemini": "https://generativelanguage.googleapis.com/v1/models?key={key}",
    "groq": "https://api.groq.com/openai/v1/models",
    "deepseek": "https://api.deepseek.com/v1/models",
}


class OnboardingPayload(BaseModel):
    user_id: str
    provider: str = "openrouter"
    api_key: str
    default_model: str | None = "gpt-4o-mini"
    theme: str | None = "dark"
    language: str | None = "en"
    first_chat_sent: bool = False


class OnboardingResponse(BaseModel):
    status: str
    user_id: str
    provider_valid: bool
    model_ready: bool
    message: str
    setup_complete: bool


async def _validate_api_key(provider: str, api_key: str) -> bool:
    """Quick validation — hits the provider's /models endpoint."""
    if provider not in SUPPORTED_PROVIDERS:
        return True  # Unknown provider — assume valid
    url = SUPPORTED_PROVIDERS[provider].format(key=api_key)
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        client = get_shared_async_client()
        resp = await client.get(url, headers=headers, timeout=8.0)
        return resp.status_code in (200, 206)
    except Exception as exc:
        logger.debug(f"API key validation request failed: {exc}")
        return False


def _save_user_preferences(payload: OnboardingPayload) -> bool:
    """Save preferences to Supabase or local fallback."""
    prefs = {
        "user_id": payload.user_id,
        "theme": payload.theme,
        "default_model": payload.default_model,
        "auto_save": True,
        "custom_shortcuts": {
            "provider": payload.provider,
            "language": payload.language,
            "onboarding_completed_at": time.time(),
        },
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    try:
        from database.supabase_client import db

        if db.client:
            db.client.table("user_preferences").upsert(prefs).execute()
            logger.info(f"Onboarding prefs saved to Supabase for {payload.user_id}")
            return True
    except Exception as exc:
        logger.debug(f"Supabase preference save failed: {exc}")

    # Local fallback
    try:
        import json

        p = pathlib.Path("data/user_prefs")
        p.mkdir(parents=True, exist_ok=True)
        safe = payload.user_id.replace("/", "_")[:40]
        # বাংলা (#2290 family-D partial): user_id-derived প্রেফ-পথে realpath-normalize
        # + ভিত্তি-containment — যাচাই ব্যর্থ হলে লেখা হয় না (False)।
        base_real = os.path.realpath(str(p))
        target_real = os.path.realpath(str(p / f"{safe}.json"))
        if not target_real.startswith(base_real + os.sep):
            logger.warning("Local preference save rejected: path containment failed")
            return False
        with open(target_real, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(prefs, indent=2))
        return True
    except Exception as exc:
        logger.warning(f"Local preference save failed: {exc}")
        return False


@router.post("/complete", response_model=OnboardingResponse)
async def complete_onboarding(payload: OnboardingPayload):
    """
    Complete user onboarding:
    1. Validate API key against provider
    2. Save user preferences (theme, model, language)
    3. Return readiness status
    """
    logger.info(
        f"Onboarding completion request for user={payload.user_id} provider={payload.provider}"
    )

    # 1. Validate API key
    provider_valid = await _validate_api_key(payload.provider, payload.api_key)
    if not provider_valid:
        logger.warning(f"API key validation failed for {payload.provider}")

    # 2. Save preferences (even if key invalid — user can fix later)
    _save_user_preferences(payload)

    # 3. Optionally store encrypted key in secure_credential_store
    if provider_valid and payload.api_key:
        try:
            from core.security.secure_credential_store import SecureCredentialStore

            store = SecureCredentialStore()
            store.set(f"{payload.user_id}:{payload.provider}_api_key", payload.api_key)
        except Exception as exc:
            logger.debug(f"Credential store failed: {exc}")

    model_ready = provider_valid and bool(payload.default_model)

    if not provider_valid:
        message = (
            f"⚠️ API key validation for '{payload.provider}' failed. "
            "You can still explore SupremeAI with free-tier models. "
            "Update your key in Settings anytime."
        )
    elif model_ready:
        message = f"🚀 You're all set! {payload.default_model} is ready. Start chatting or explore the Studio."
    else:
        message = "✅ Preferences saved. Select a model to complete setup."

    return OnboardingResponse(
        status="success",
        user_id=payload.user_id,
        provider_valid=provider_valid,
        model_ready=model_ready,
        message=message,
        setup_complete=model_ready and payload.first_chat_sent,
    )


@router.get("/status/{user_id}")
async def get_onboarding_status(user_id: str) -> dict[str, Any]:
    """Check if a user has completed onboarding."""
    try:
        from database.supabase_client import db

        if db.client:
            res = await asyncio.to_thread(
                lambda: (
                    db.client.table("user_preferences").select("*").eq("user_id", user_id).execute()
                )
            )
            if res.data:
                prefs = res.data[0]
                completed_at = prefs.get("custom_shortcuts", {}).get("onboarding_completed_at")
                return {
                    "user_id": user_id,
                    "onboarding_complete": bool(completed_at),
                    "completed_at": completed_at,
                    "preferences": {
                        "theme": prefs.get("theme", "dark"),
                        "default_model": prefs.get("default_model", ""),
                        "language": prefs.get("custom_shortcuts", {}).get("language", "en"),
                    },
                }
    except Exception as exc:
        logger.debug(f"Status check DB error: {exc}")

    return {"user_id": user_id, "onboarding_complete": False}


@router.delete("/reset/{user_id}")
async def reset_onboarding(user_id: str) -> dict[str, str]:
    """Reset onboarding state (for testing/support)."""
    try:
        from database.supabase_client import db

        if db.client:
            await asyncio.to_thread(
                lambda: (
                    db.client.table("user_preferences").delete().eq("user_id", user_id).execute()
                )
            )
    except Exception as exc:
        logger.warning(f"Failed to reset onboarding state for {user_id}: {exc}")
    return {"status": "reset", "user_id": user_id}


class OnboardingPlanRequest(BaseModel):
    locale: str = "en"
    source: str = "mobile"
    declared_goal: str | None = None
    persona: str = "developer"
    experience_level: str = "intermediate"


class OnboardingSignalRequest(BaseModel):
    user_id: str = "default"
    step_id: str
    signal: dict[str, Any] = {}


@router.post("/plan")
async def build_onboarding_plan(req: OnboardingPlanRequest):
    """ADVANCED: Generates a personalized onboarding DAG based on user intent and persona.

    বাংলা (2026-12-09 fix): আগে ``LearningLoop.get_instance()`` / ``loop.personalize_flow()``
    — এই API গুলো কখনো ছিল না (AttributeError → সবসময় fallback, কিন্তু প্রতিবার warning
    noise)। এখন: intent/persona একটি সত্যিকারের evolution signal হিসেবে রেকর্ড হয়
    (learn কাজটা এখানেই), আর প্ল্যানটা সৎ fallback — কোনো fabricated personalization নয়।
    """
    try:
        from adaptive_engine.learning_loop import EvolutionSignal, get_learning_loop

        get_learning_loop().record_signal(
            EvolutionSignal(
                kind="onboarding_intent",
                description="Onboarding plan requested",
                evidence=[
                    {
                        "persona": req.persona,
                        "experience_level": req.experience_level,
                        "declared_goal": req.declared_goal,
                        "source": req.source,
                    }
                ],
            )
        )
    except Exception as e:
        logger.warning(f"[Onboarding] intent signal not recorded (honest skip): {e}")
    return {
        "status": "fallback",
        "steps": [
            {"id": "welcome", "title": "Welcome to SupremeAI", "required": True},
            {"id": "ready", "title": "Get Started", "required": True},
        ],
    }


@router.post("/signal")
async def record_onboarding_signal(sig: OnboardingSignalRequest):
    """ADVANCED: Records real-time user interaction signals to train the AdaptiveEngine.

    বাংলা (2026-12-09 fix): ``LearningLoop.get_instance()`` + kwargs
    ``record_signal(user_id=..., signal_type=...)`` + ``loop.suggest()`` — তিনটাই
    ভুল API (TypeError/AttributeError → সবসময় "skipped", কোনো signal কখনো জমা
    হয়নি)। এখন: সঠিক ``record_signal(EvolutionSignal)`` দিয়ে persistence, আর
    reorder-এর জন্য কোনো suggestion API নেই — সৎ খালি list (ফাঁকা নয়, fabricated নয়)।
    """
    try:
        from adaptive_engine.learning_loop import EvolutionSignal, get_learning_loop

        get_learning_loop().record_signal(
            EvolutionSignal(
                kind="onboarding_interaction",
                description=f"Onboarding step interaction: {sig.step_id}",
                evidence=[{"step_id": sig.step_id, "user_id": sig.user_id, **sig.signal}],
            )
        )
        return {"status": "recorded", "reorder": []}
    except Exception as e:
        logger.debug(f"[Onboarding] Signal recording skipped: {e}")
        # বাংলা (CodeQL stack-trace-exposure): response-এ শ্রেণি-নাম; বিস্তারিত logger.debug-এ।
        return {"status": "skipped", "error": type(e).__name__}
