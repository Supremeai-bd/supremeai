"""Hot-path SemanticCache hook for LLMGateway.acompletion.

# বাংলা মন্তব্য: LLM কল করার আগে SemanticCache চেক করে এবং সফল non-streaming
# রেসপন্স হলে ক্যাশে সংরক্ষণ করে (fail-open — ক্যাশ এররে মূল কল কখনো ভাঙবে না)।
"""

from __future__ import annotations

import os
from typing import Any

from core.monitoring.logging_config import logger

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_FALSY = frozenset({"0", "false", "no", "off"})

_CACHE_INSTANCE: Any | None = None
_CACHE_INIT_FAILED = False


def semantic_cache_enabled() -> bool:
    """Return True when hot-path semantic cache is active.

    Production default is ON (`1`). Under pytest it defaults OFF unless
    `SUPREMEAI_SEMANTIC_CACHE_ENABLED=1` is explicitly set so existing
    completion unit tests remain deterministic.
    """
    raw = (os.getenv("SUPREMEAI_SEMANTIC_CACHE_ENABLED") or "").strip().lower()
    if raw in _TRUTHY:
        return True
    if raw in _FALSY:
        return False
    return not bool(os.getenv("PYTEST_CURRENT_TEST"))


def _get_cache() -> Any | None:
    global _CACHE_INSTANCE, _CACHE_INIT_FAILED
    if _CACHE_INSTANCE is not None:
        return _CACHE_INSTANCE
    if _CACHE_INIT_FAILED:
        return None
    try:
        from core.cache.semantic_cache import SemanticCache

        _CACHE_INSTANCE = SemanticCache()
        return _CACHE_INSTANCE
    except Exception as exc:  # pragma: no cover - optional vector backend
        _CACHE_INIT_FAILED = True
        logger.debug("[SemanticCacheHook] unavailable (fail-open): %s", exc)
        return None


def reset_semantic_cache_hook_for_tests() -> None:
    global _CACHE_INSTANCE, _CACHE_INIT_FAILED
    _CACHE_INSTANCE = None
    _CACHE_INIT_FAILED = False


async def maybe_semantic_cache_lookup(
    *,
    prompt_text: str,
    task_type: str,
    tenant_id: str | None,
    stream: bool,
) -> dict[str, Any] | None:
    """Check SemanticCache before hitting external LLM providers."""
    if stream or not prompt_text or not semantic_cache_enabled():
        return None
    cache = _get_cache()
    if cache is None:
        return None
    try:
        entry = await cache.query_similar(
            prompt_text,
            task_type=task_type,
            user_id=str(tenant_id) if tenant_id else None,
        )
        if entry is not None and getattr(entry, "response", None):
            return {
                "success": True,
                "text": entry.response,
                "model": getattr(entry, "model", "cached_semantic"),
                "cost": 0.0,
                "cached": True,
                "cache_provider": getattr(entry, "provider", "semantic_cache"),
            }
    except Exception as exc:
        logger.debug("[SemanticCacheHook] lookup skipped (fail-open): %s", exc)
    return None


async def maybe_semantic_cache_store(
    *,
    prompt_text: str,
    response_text: str,
    provider: str,
    model: str,
    task_type: str,
    tenant_id: str | None,
    stream: bool,
) -> None:
    """Best-effort store of a successful non-streaming completion."""
    if stream or not prompt_text or not response_text or not semantic_cache_enabled():
        return
    backend = _get_cache()
    if backend is None:
        return
    try:
        # Vector-backed ExperienceDatabase store (not a Redis key write).
        await backend.set(
            prompt_text,
            response_text,
            provider=provider,
            model=model,
            task_type=task_type,
            user_id=str(tenant_id) if tenant_id else None,
        )
    except Exception as exc:
        logger.debug("[SemanticCacheHook] store skipped (fail-open): %s", exc)
