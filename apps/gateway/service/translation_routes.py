"""Zero-bundle JIT UI translation bridge (/api/v1/localization/ai-translate) — moved out of gateway/service/app.py, behaviour unchanged (seam contract: route_seam)."""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .providers.adapters import PROVIDER_CONFIGS
from .route_seam import seam as _seam

logger = logging.getLogger("supremeai.gateway")
router = APIRouter()


# ── Zero-Bundle Dynamic JIT Translation Bridge (Master Blueprint §3) ──
# বাংলা মন্তব্য: মেমোরি ও রেডিস ক্যাশযুক্ত গতিশীল অনুবাদ ব্রিজ — একবার অনুবাদ হলে সারাজীবন ফ্রি,
# তবে অনুবাদ ব্যর্থ হলে কখনোই ইংরেজি ফলব্যাক ক্যাশে দূষিত (poison) করা হয় না।
import re as _re
from collections import OrderedDict as _OrderedDict

_MAX_LOCAL_TRANSLATION_ENTRIES = 4096
_LANG_CODE_RE = _re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})?$")
_LOCAL_TRANSLATION_CACHE: _OrderedDict[tuple[str, str], str] = _OrderedDict(
    [
        (("bn", "chat"), "চ্যাট"),
        (("bn", "settings"), "সেটিংস"),
        (("bn", "projects"), "প্রজেক্টস"),
        (("bn", "plugins"), "প্লাগইন"),
        (("bn", "send"), "পাঠান"),
        (("bn", "cancel"), "বাতিল"),
        (("bn", "save"), "সংরক্ষণ"),
        (("bn", "edit"), "সম্পাদনা"),
        (("bn", "delete"), "মুছুন"),
        (("bn", "new_session"), "নতুন চ্যাট"),
    ]
)


def _put_local_translation(cache_tuple: tuple[str, str], value: str) -> None:
    _LOCAL_TRANSLATION_CACHE[cache_tuple] = value
    _LOCAL_TRANSLATION_CACHE.move_to_end(cache_tuple)
    while len(_LOCAL_TRANSLATION_CACHE) > _MAX_LOCAL_TRANSLATION_ENTRIES:
        _LOCAL_TRANSLATION_CACHE.popitem(last=False)


class TranslationRequest(BaseModel):
    key: str
    target_lang: str
    source_lang: str = "en"
    context: str = "ui"


@router.post("/api/v1/localization/ai-translate")
async def dynamic_ai_translate(req: TranslationRequest) -> dict[str, Any]:
    """Zero-Bundle Dynamic JIT Translation endpoint with bounded LRU & Redis cache."""
    clean_key = (req.key or "").strip()
    target = (req.target_lang or "en").strip().lower()
    if not clean_key or target == "en":
        return {"translation": clean_key, "cached": True, "target_lang": target}

    # বাংলা মন্তব্য: ব্যক্তিগত চ্যাট মেসেজ বা বড় পেলোড যাতে গ্লোবাল UI ক্যাশে না ঢোকে তার কঠোর সীমা
    if len(clean_key) > 240 or "\n" in clean_key or "\r" in clean_key:
        raise HTTPException(
            status_code=400,
            detail="Translation key must be a single-line UI phrase of at most 240 characters",
        )
    if not _LANG_CODE_RE.match(target):
        raise HTTPException(status_code=400, detail="Invalid target_lang format")

    cache_tuple = (target, clean_key)
    if cache_tuple in _LOCAL_TRANSLATION_CACHE:
        _LOCAL_TRANSLATION_CACHE.move_to_end(cache_tuple)
        return {
            "translation": _LOCAL_TRANSLATION_CACHE[cache_tuple],
            "cached": True,
            "target_lang": target,
            "source": "memory",
        }

    redis_url = os.getenv("REDIS_URL", "")
    if redis_url:
        try:
            import redis.asyncio as aioredis

            r = aioredis.from_url(redis_url, decode_responses=True)
            try:
                cached_val = await r.get(f"jit_trans:{target}:{clean_key}")
            finally:
                await r.aclose()
            if cached_val:
                _put_local_translation(cache_tuple, cached_val)
                return {
                    "translation": cached_val,
                    "cached": True,
                    "target_lang": target,
                    "source": "redis",
                }
        except Exception as exc:
            logger.debug(f"[translation_bridge] redis read skipped: {exc}")
    else:
        # বাংলা মন্তব্য (prod-audit P2): REDIS_URL (plain redis://) production-এ set নেই —
        # gateway আসলে UPSTASH_REDIS_REST_* (HTTPS REST) ব্যবহার করে, যা আগে এখানে পড়াই
        # হতো না, ফলে translation cache কখনো hit করত না। cache.py-এর tier তালিকার একই
        # env জোড়া REST GET দিয়ে পড়ুন (redis.asyncio থাকলেও Upstash REST URL-এ চলে না)।
        _upstash_key = f"jit_trans:{target}:{clean_key}"
        for _tier in (1, 2, 3, 4, 5):
            _suffix = "" if _tier == 1 else ("SECONDARY_" if _tier == 2 else "TERTIARY_" if _tier == 3 else "QUATERNARY_" if _tier == 4 else "QUINARY_")
            _rest_url = (os.getenv(f"UPSTASH_REDIS_{_suffix}REST_URL") or "").strip().rstrip("/")
            _rest_token = (os.getenv(f"UPSTASH_REDIS_{_suffix}REST_TOKEN") or "").strip()
            if not _rest_url.startswith("http") or len(_rest_token) < 8:
                continue
            try:
                import httpx as _httpx

                async with _httpx.AsyncClient(timeout=1.5) as _client:
                    _resp = await _client.get(
                        f"{_rest_url}/get/{_upstash_key}",
                        headers={"Authorization": f"Bearer {_rest_token}"},
                    )
                _cached = (_resp.json() or {}).get("result") if _resp.status_code == 200 else None
            except Exception as _exc:
                logger.debug(f"[translation_bridge] upstash read skipped: {_exc}")
                _cached = None
            if _cached:
                _put_local_translation(cache_tuple, _cached)
                return {
                    "translation": _cached,
                    "cached": True,
                    "target_lang": target,
                    "source": "upstash",
                }
            break

    translated: Optional[str] = None
    try:
        candidates = _seam("squad").get_candidate_slots()
        prompt = (
            f"Translate this short software UI phrase from English to '{target}'. "
            f"Return ONLY the direct translation, no quotes or commentary:\n{clean_key}"
        )
        for provider, slot in candidates[:3]:
            cfg = PROVIDER_CONFIGS.get(provider) or {}
            default_model = str(cfg.get("default_model") or "")
            if not default_model:
                continue
            try:
                status_code, resp_json, latency_ms = await _seam("forward_chat_completion")(
                    provider,
                    slot.api_key,
                    default_model,
                    {
                        "model": default_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": 80,
                        "temperature": 0.1,
                    },
                )
                if status_code == 200 and isinstance(resp_json, dict):
                    _seam("squad").report_success(provider, slot, latency_ms)
                    choices = resp_json.get("choices") or []
                    raw_text = (
                        ((choices[0].get("message") or {}).get("content") if choices else "") or ""
                    ).strip().strip("\"'")
                    if raw_text and "\n" not in raw_text and raw_text.lower() != clean_key.lower():
                        translated = raw_text
                        break
            except Exception as inner_exc:
                logger.debug(f"[translation_bridge] candidate {provider} failed: {inner_exc}")
    except Exception as exc:
        logger.debug(f"[translation_bridge] provider pool unavailable: {exc}")

    if not translated:
        # বাংলা মন্তব্য: অনুবাদ না পেলে কখনোই ভুল ইংরেজি স্ট্রিং ক্যাশে জমা করা হবে না (সৎ ফলব্যাক)
        return {
            "translation": clean_key,
            "cached": False,
            "fallback": True,
            "target_lang": target,
            "key": clean_key,
        }

    _put_local_translation(cache_tuple, translated)

    if redis_url:
        try:
            import redis.asyncio as aioredis

            r = aioredis.from_url(redis_url, decode_responses=True)
            try:
                # বাংলা মন্তব্য: setex deprecated; SET ... EX (৭ দিন) ব্যবহার করি।
                await r.set(f"jit_trans:{target}:{clean_key}", translated, ex=604800)
            finally:
                await r.aclose()
        except Exception as exc:
            logger.debug(f"[translation_bridge] redis write skipped: {exc}")

    return {
        "translation": translated,
        "cached": False,
        "fallback": False,
        "target_lang": target,
        "key": clean_key,
    }
