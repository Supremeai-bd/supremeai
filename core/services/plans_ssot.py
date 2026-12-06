"""
Plans SSOT — Canonical Pricing & Rate-Limit Loader.

# বাংলা মন্তব্য: plan-এর তথ্য তিন স্তরে মেলানো হয় (পরের স্তর আগেরটাকে override করে):
#   1. code limits (`CODE_TIER_LIMITS`) — tenant_admin-এর পুরনো TIER_DEFAULTS, হুবহু
#   2. `core/config/pricing_tiers.json` → `tiers.*` (billing যেটা পড়ে: name,
#      monthly_credits_usd → price_usd, max_parallel_tasks)
#   3. Control-Plane key `plans.catalog` — {plan: {field: value}} (admin PUT /config)
# DB override-এর limit field অবশ্যই non-negative int হতে হবে, নইলে বাদ (fail-closed
# to code limits)। DB/JSON না থাকলে আচরণ আগের মতোই থাকে।
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

LIMIT_FIELDS: tuple[str, ...] = (
    "requests_per_minute",
    "max_tokens_per_day",
    "max_concurrent_sessions",
)

# Tier limits (match frontend TIER_LIMITS) — moved verbatim from tenant_admin.TIER_DEFAULTS.
CODE_TIER_LIMITS: dict[str, dict[str, int]] = {
    "free": {
        "requests_per_minute": 20,
        "max_tokens_per_day": 50_000,
        "max_concurrent_sessions": 2,
    },
    "starter": {
        "requests_per_minute": 60,
        "max_tokens_per_day": 200_000,
        "max_concurrent_sessions": 5,
    },
    "pro": {
        "requests_per_minute": 200,
        "max_tokens_per_day": 1_000_000,
        "max_concurrent_sessions": 20,
    },
    "enterprise": {
        "requests_per_minute": 999,
        "max_tokens_per_day": 9_999_999,
        "max_concurrent_sessions": 100,
    },
}

_PRICING_JSON = Path(__file__).resolve().parents[1] / "config" / "pricing_tiers.json"


def _load_json_tiers() -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(_PRICING_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.debug("plans_ssot: pricing_tiers.json unavailable: %s", exc)
        return {}
    tiers = raw.get("tiers") if isinstance(raw, dict) else None
    if not isinstance(tiers, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for plan, cfg in tiers.items():
        if not isinstance(cfg, dict):
            continue
        entry: dict[str, Any] = {
            k: v for k, v in cfg.items() if k in ("name", "max_parallel_tasks")
        }
        if "monthly_credits_usd" in cfg:
            entry["price_usd"] = cfg["monthly_credits_usd"]
        out[str(plan).lower()] = entry
    return out


def _db_overrides() -> dict[str, dict[str, Any]]:
    try:
        from core.database.control_plane_client import get_control_plane_config

        catalog = get_control_plane_config("plans.catalog", None)
    except Exception as exc:
        logger.debug("plans_ssot control-plane lookup failed: %s", exc)
        return {}
    if not isinstance(catalog, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for plan, cfg in catalog.items():
        if not isinstance(cfg, dict):
            continue
        clean: dict[str, Any] = {}
        for field, value in cfg.items():
            if field in LIMIT_FIELDS and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                logger.warning(
                    "plans.catalog[%s].%s rejected (needs non-negative int)", plan, field
                )
                continue
            clean[str(field)] = value
        out[str(plan).lower()] = clean
    return out


def all_plans() -> dict[str, dict[str, Any]]:
    """Every known plan, merged code limits → pricing JSON → control-plane overrides."""
    merged: dict[str, dict[str, Any]] = {
        plan: dict(limits) for plan, limits in CODE_TIER_LIMITS.items()
    }
    for layer in (_load_json_tiers(), _db_overrides()):
        for plan, cfg in layer.items():
            merged[plan] = {**merged.get(plan, {}), **cfg}
    for plan, cfg in merged.items():
        cfg["id"] = plan
        cfg.setdefault("price_usd", None)
        cfg["rpm"] = cfg.get("requests_per_minute", CODE_TIER_LIMITS["free"]["requests_per_minute"])
    return merged


def tier_limits() -> dict[str, dict[str, int]]:
    """``{plan: {requests_per_minute, max_tokens_per_day, max_concurrent_sessions}}`` for tenant admin."""
    free = CODE_TIER_LIMITS["free"]
    return {
        plan: {field: int(cfg.get(field, free[field])) for field in LIMIT_FIELDS}
        for plan, cfg in all_plans().items()
    }


def get_plan(plan_id: str) -> dict[str, Any]:
    """Return canonical plan metadata (unknown plan → free)."""
    key = (plan_id or "free").strip().lower()
    plans = all_plans()
    return dict(plans.get(key, plans["free"]))


def get_plan_rpm(plan_id: str) -> int:
    """Return requests-per-minute limit for the given plan."""
    return int(get_plan(plan_id)["rpm"])
