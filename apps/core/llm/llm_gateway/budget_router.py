# backend/core/llm/llm_gateway/budget_router.py
"""Adoption Part 6 — budget-aware model downgrade (spend data → routing signal)।

বাংলা মন্তব্য: `spend_meter` প্রতিটি tenant/tier-এর খরচ Redis-এ (`cost_guard:{tenant}:{tier}:spent`)
জমায়, `CostGuard.validate_budget` tier-ভিত্তিক daily cap জানে — কিন্তু এতদিন কেউ এই
data দিয়ে model বাছাই বদলায়নি। এই module শুধু সেই সিদ্ধান্তটা যোগ করে:

- দিনের খরচ cap-এর 80% ছাড়ালে (threshold) cheap model-এ নামে; cap পেরুলে যত্নঠিকই তাই;
- spend data না থাকলে downgrade নয় (keep) — বানানো সংখ্যা দিয়ে সিদ্ধান্ত নয়;
- already cheap model হলে keep;
- পুরো downgrade পথ flag-gated (`SUPREMEAI_BUDGET_DOWNGRADE_ENABLED`, default ON —
  ২০২৬-১২-২৯ audit P1) — explicit off দিলে আচরণ হুবহু আগের মতো; কোনো ত্রুটিতেও inference ভাঙে না
  (hot-path fail-open-keep, তবে ব্যর্থতা warning log-এ দৃশ্যমান)।
"""

from __future__ import annotations

import math
import os
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from core.monitoring.logging_config import logger

DEFAULT_CHEAP_MODEL = "deepseek-r1"  # config_layer_routes-এর default_model-এর সাথে একই সস্তা tier
DEFAULT_THRESHOLD = 0.8
_DAILY_CAP_MULTIPLIER = 10.0  # CostGuard._daily_cap-এর একই হিসাব (tier_limit × 10)


@dataclass(frozen=True)
class BudgetDecision:
    action: str  # "keep" | "downgrade"
    model: str | None  # downgrade হলে cheap model; keep হলে None (caller current রাখে)
    fraction: float | None  # spent/budget — data না থাকলে None
    reason: str


def _valid_amount(value: Any) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num < 0:
        return None
    return num


def budget_fraction(spent: Any, budget: Any) -> float | None:
    """spent/budget — budget অকার্যকর বা spent অজানা হলে None (সিদ্ধান্ত নেওয়া যাবে না)।"""
    spent_v = _valid_amount(spent)
    budget_v = _valid_amount(budget)
    if spent_v is None or budget_v is None or budget_v <= 0:
        return None
    return spent_v / budget_v


def downgrade_decision(
    *,
    spent: Any,
    budget: Any,
    current_model: str | None,
    cheap_model: str = DEFAULT_CHEAP_MODEL,
    threshold: float = DEFAULT_THRESHOLD,
) -> BudgetDecision:
    """Pure সিদ্ধান্ত (test seam): data নেই → keep; fraction ≥ threshold/exhausted → downgrade।"""
    fraction = budget_fraction(spent, budget)
    if fraction is None:
        reason = "no_budget" if _valid_amount(budget) in (None, 0.0) else "no_spend_data"
        return BudgetDecision("keep", None, None, reason)
    if current_model == cheap_model:
        return BudgetDecision("keep", None, fraction, "already_cheap")
    if fraction >= 1.0:
        return BudgetDecision("downgrade", cheap_model, fraction, "budget_exhausted")
    if fraction >= threshold:
        return BudgetDecision("downgrade", cheap_model, fraction, "budget_threshold")
    return BudgetDecision("keep", None, fraction, "within_budget")


def downgrade_enabled(env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    # বাংলা: default ON (২০২৬-১২-২৯ audit P1) — শুধু explicit off বন্ধ করে।
    return str(source.get("SUPREMEAI_BUDGET_DOWNGRADE_ENABLED") or "").strip().lower() not in (
        "0", "false", "no", "off",
    )


def resolve_cheap_model(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    value = str(source.get("SUPREMEAI_BUDGET_CHEAP_MODEL") or "").strip()
    return value or DEFAULT_CHEAP_MODEL


def resolve_threshold(env: Mapping[str, str] | None = None) -> float:
    source = os.environ if env is None else env
    raw = _valid_amount(source.get("SUPREMEAI_BUDGET_DOWNGRADE_THRESHOLD"))
    if raw is None or raw <= 0 or raw > 1:
        return DEFAULT_THRESHOLD
    return raw


def resolve_daily_budget(
    tier: str | None,
    guard: Any = None,
    env: Mapping[str, str] | None = None,
) -> float | None:
    """budget = env override (`SUPREMEAI_BUDGET_DAILY_USD`) নাহলে CostGuard tier daily cap।"""
    source = os.environ if env is None else env
    override = _valid_amount(source.get("SUPREMEAI_BUDGET_DAILY_USD"))
    if override is not None and override > 0:
        return override
    if not tier:
        return None
    limits = getattr(guard, "tier_limits", None)
    if isinstance(limits, Mapping):
        per_task = _valid_amount(limits.get(tier))
        if per_task is not None and per_task > 0:
            return per_task * _DAILY_CAP_MULTIPLIER
    return None


async def read_spend(
    tenant_id: str,
    tier: str | None,
    *,
    _get_cache: Callable[[str], Awaitable[Any]] | None = None,
) -> float | None:
    """Redis `cost_guard:{tenant}:{tier}:spent` পড়া (validate_budget-এর একই key) —

    কোনো ত্রুটি/data-ঘাটতিতে None ফেরত (caller keep করবে; fail-open-keep, চুপচাপ নয় —
    debug log-এ কারণ থাকে)।
    """
    key = f"cost_guard:{tenant_id}:{(tier or 'unknown').strip() or 'unknown'}:spent"
    try:
        getter = _get_cache
        if getter is None:
            from core.cache.redis_manager import redis_manager

            getter = redis_manager.get_cache
        raw = await getter(key)
    except Exception as read_err:  # noqa: BLE001 - hot path: data নেই মানে keep
        logger.debug(f"[BudgetRouter] spend read unavailable — keeping model | key={key} | err={read_err}")
        return None
    return _valid_amount(raw)


async def maybe_downgrade_model(
    *,
    tenant_id: str | None,
    tier: str | None,
    current_model: str | None,
    env: Mapping[str, str] | None = None,
    guard: Any = None,
    _get_cache: Callable[[str], Awaitable[Any]] | None = None,
) -> str | None:
    """Flag ON হলে budget fraction দেখে cheap model ফেরত; নাহলে current-ই ফেরত।

    কোনো অবস্থাতেই exception ছড়ায় না — hot path কখনো budget-check-এ ভাঙে না,
    তবে downgrade/skipped দুটোই দৃশ্যমান log-এ যায়।
    """
    if not current_model or not tenant_id or not downgrade_enabled(env):
        return current_model
    try:
        active_guard = guard
        if active_guard is None:
            from core.llm.llm_gateway.spend_meter import get_cost_guard

            active_guard = get_cost_guard()
        spent = await read_spend(tenant_id, tier, _get_cache=_get_cache)
        budget = resolve_daily_budget(tier, active_guard, env)
        decision = downgrade_decision(
            spent=spent,
            budget=budget,
            current_model=current_model,
            cheap_model=resolve_cheap_model(env),
            threshold=resolve_threshold(env),
        )
        if decision.action == "downgrade" and decision.model:
            logger.info(
                f"[BudgetRouter] downgrade {current_model} -> {decision.model} | "
                f"tenant={tenant_id} tier={tier} fraction={decision.fraction} reason={decision.reason}"
            )
            return decision.model
        return current_model
    except Exception as router_err:  # noqa: BLE001 - budget পথ inference ভাঙবে না
        logger.warning(f"[BudgetRouter] downgrade check skipped — keeping {current_model} | err={router_err}")
        return current_model
