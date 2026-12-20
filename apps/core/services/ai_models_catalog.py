"""
AI Models Catalog — Canonical Model Registry SSOT.

# বাংলা মন্তব্য: hardcoded model ID-র বদলে alias দিয়ে মডেল খোঁজা হয়।
# Resolution (পরের স্তর জেতে):
#   1. code default — `default_chat` = registry `provider.default_model_chat`,
#      `default_fast`/`default_reasoning` = registry `provider.fallback_order`
#      (তাই এই module আর config_registry কখনো আলাদা model বলে না)
#   2. Control-Plane key `provider.default_model_chat` / `provider.fallback_order`
#   3. Control-Plane key `ai_models.catalog` — {alias: {id, provider, tier}}
# `id` ফাঁকা/ভুল type হলে override বাদ (fail-closed to default)।
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_ALIAS = "default_chat"


def _cp(key: str) -> Any:
    try:
        from core.database.control_plane_client import get_control_plane_config

        return get_control_plane_config(key)
    except Exception as exc:
        logger.debug("ai_models_catalog control-plane lookup failed for %s: %s", key, exc)
        from core.services.config_registry import REGISTRY

        return REGISTRY[key].default


def _spec(model_id: str, tier: str) -> dict[str, Any]:
    provider = model_id.split("/", 1)[0] if "/" in model_id else "unknown"
    return {"id": model_id, "provider": provider, "tier": tier}


def default_models() -> dict[str, dict[str, Any]]:
    """Alias → spec derived from the registry provider keys (DB-overridable)."""
    chat = str(_cp("provider.default_model_chat"))
    order = [str(m) for m in (_cp("provider.fallback_order") or ()) if m] or [chat]
    return {
        "default_chat": _spec(chat, "free"),
        "default_reasoning": _spec(order[1] if len(order) > 1 else chat, "pro"),
        "default_fast": _spec(order[-1], "free"),
    }


def get_model_spec(alias: str) -> dict[str, Any]:
    """Return canonical model spec for an alias (catalog override → registry-derived default)."""
    key = (alias or DEFAULT_ALIAS).strip()
    try:
        from core.database.control_plane_client import get_control_plane_config

        catalog = get_control_plane_config("ai_models.catalog", None)
    except Exception as exc:
        logger.debug("ai_models.catalog control-plane lookup failed: %s", exc)
        catalog = None
    if isinstance(catalog, dict):
        entry = catalog.get(key)
        if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"].strip():
            return dict(entry)
        if entry is not None:
            logger.warning("ai_models.catalog[%s] rejected (needs non-empty string 'id')", key)
    defaults = default_models()
    return dict(defaults.get(key, defaults[DEFAULT_ALIAS]))


def get_model_id(alias: str) -> str:
    """Return the canonical model ID string for the given alias."""
    return str(get_model_spec(alias)["id"])
