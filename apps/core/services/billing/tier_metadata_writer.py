"""app_metadata.tier writer — checkout/webhook success-path-এর entitlement লেখক (#3015)।

বাংলা: #3015 অডিটে প্রমাণিত — reader আছে (`adminRealData.ts mapAuthUser` →
`app.tier || app.plan || meta.plan`), কিন্তু কোনো writer নেই; তাই checkout/webhook
সফল হলেও এজ-অ্যাডমিন ড্যাশবোর্ড সবসময় 'Free' দেখায় ও MRR কাল্পনিক থাকে।

নিয়ম (linking.write_link ক্যানোনিকাল প্যাটার্ন অনুসরণ):
* লেখা হয় **app_metadata**-তে (শুধু service-role লিখতে পারে; user_metadata ইউজার
  নিজেই বদলাতে পারে — তাই নয়)।
* GoTrue admin update app_metadata পুরোটা REPLACE করে, তাই read-merge-write
  বাধ্যতামূলক — নাহলে role/telegram সহ বাকি metadata উধাও হয়ে যায়।
* tier মান ক্যানোনিকাল capitalized TIERS চুক্তি: Free / Pro / Enterprise।
* অজানা ইনপুটে ভুয়া tier অনুমান নয় — ``None``/raise (Operator Creed: UNKNOWN/safe fallback)।
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from core.monitoring.logging_config import logger

# বাংলা: edge gateway-র TIERS set = ['Free', 'Pro', 'Enterprise'] (adminRealData.ts)।
# কী = pricing_tiers.json / SUBSCRIPTION_PLANS-এর lowercase key; মান = লেখা রূপ।
CANONICAL_TIERS: dict[str, str] = {
    "free": "Free",
    "pro": "Pro",
    "enterprise": "Enterprise",
}
DEFAULT_TIER = "Free"


class TierWriteUnavailable(RuntimeError):
    """বাংলা: Supabase admin অনুপলব্ধ / লেখা ব্যর্থ / ইনপুট অবৈধ।

    কলার (webhook) ধরে non-2xx দেবে — তখনই provider-এর durable retry
    entitlement-ও tier-ও consistent রাখে (নীরব fallback নয়)।
    """


def canonical_tier(raw: Any) -> str | None:
    """বাংলা: lowercase/মিশ্র-কেস ইনপুট → ক্যানোনিকাল capitalized tier; অজানা → ``None``।"""
    if not isinstance(raw, str):
        return None
    return CANONICAL_TIERS.get(raw.strip().lower())


def tier_from_price_id(price_id: Any) -> str | None:
    """বাংলা: Stripe price_id → ক্যানোনিকাল tier (SSOT catalog ``billing_plans`` থেকে)।

    নতুন কোনো hardcode মানচিত্র নয় (Rule 16/17) — একমাত্র checkout-catalog ই
    প্রাইস→tier সত্য; অজানা price_id → ``None`` (কলার সিদ্ধান্ত নেবে)।
    """
    if not isinstance(price_id, str) or not price_id.strip():
        return None
    # বাংলা: ফাংশনের ভেতরে লোকাল ইমপোর্ট — টেস্টে SSOT catalog monkeypatch সহজ হয়।
    from core.services.billing import billing_plans

    for key, plan in billing_plans.SUBSCRIPTION_PLANS.items():
        if plan.id == price_id:
            return CANONICAL_TIERS.get(key)
    return None


def _subscription_price_id(subscription: dict[str, Any]) -> str | None:
    """বাংলা: subscription items-এর প্রথম price id (roster parse — রক্ষণশীল)।"""
    items = subscription.get("items")
    data = items.get("data") if isinstance(items, dict) else None
    if not isinstance(data, list) or not data:
        return None
    first = data[0]
    if not isinstance(first, dict):
        return None
    price = first.get("price")
    if isinstance(price, dict):
        pid = price.get("id")
        if isinstance(pid, str) and pid.strip():
            return pid
    return None


def subscription_user_id(subscription: dict[str, Any]) -> str | None:
    """বাংলা: subscription.metadata.user_id বের করা; অমীমাংসিত → ``None``।

    checkout-এ ``subscription_data.metadata`` সেট করা থাকলে Stripe সেটি
    subscription-এ কপি করে — পুরনো subscription-এ না থাকলে reverse-write
    skip (log হবে) — ভুয়া user অনুমান নয়।
    """
    metadata = subscription.get("metadata")
    if isinstance(metadata, dict):
        uid = metadata.get("user_id")
        if isinstance(uid, str) and uid.strip():
            return uid.strip()
    return None


def tier_for_subscription_event(subscription: dict[str, Any]) -> tuple[str, str] | None:
    """বাংলা: customer.subscription.updated/deleted object → (tier, reason) বা ``None`` (skip)।

    নিয়ম (reverse-write #3015):
    * ``status == "canceled"`` → Free (cancellation)।
    * চলমান subscription-এ পরিচিত price → সেই tier (downgrade/upgrade ম্যাপ)।
    * ``cancel_at_period_end`` কেবল প্ল্যান-শেষ সংকেত — status active থাকায়
      তখনই টিয়ার বদল নয় (পরবর্তী updated/deleted ইভেন্টেই সঠিক লেখা হবে)।
    * user/price অমীমাংসিত → ``None`` — ভুয়া tier অনুমান নয়।
    """
    if not isinstance(subscription, dict):
        return None
    status = subscription.get("status")
    if status == "canceled":
        return (DEFAULT_TIER, "canceled")
    price_id = _subscription_price_id(subscription)
    tier = tier_from_price_id(price_id) if price_id else None
    if tier:
        return (tier, "price_change")
    return None


def _admin_auth_or_raise() -> Any:
    """বাংলা: linking.write_link একই singleton পথ — core.database.supabase_client.db।"""
    from core.database.supabase_client import db

    if not db.client:
        raise TierWriteUnavailable(
            "Supabase client is not initialized — tier metadata write unavailable."
        )
    return db.client.auth.admin


async def write_user_tier(user_id: str, tier: str, *, source: str) -> str:
    """``app_metadata.tier`` লেখে (read-merge-write — বিদ্যমান metadata অক্ষত)।

    রিটার্ন: লেখা ক্যানোনিকাল tier। ব্যর্থতা/অবৈধ ইনপুটে ``TierWriteUnavailable``
    (কলার webhook-এ 503 → provider retry)। সিঙ্ক SDK কল ``asyncio.to_thread``-এ —
    ইভেন্ট-লুপ ব্লক নয় (write_link অনুরূপ)।
    """
    canonical = canonical_tier(tier)
    if canonical is None:
        raise TierWriteUnavailable(f"Unknown tier value: {tier!r}")
    if not isinstance(user_id, str) or not user_id.strip():
        raise TierWriteUnavailable("Missing user_id for tier write")
    admin = _admin_auth_or_raise()
    res = await asyncio.to_thread(admin.get_user_by_id, str(user_id))
    user = getattr(res, "user", None)
    current = dict(getattr(user, "app_metadata", None) or {})
    # বাংলা: merge — বিদ্যমান role/telegram/tokens ইত্যাদি কী অক্ষত থাকবে।
    current["tier"] = canonical
    current["tier_updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    current["tier_source"] = str(source or "unknown")
    await asyncio.to_thread(admin.update_user_by_id, str(user_id), {"app_metadata": current})
    logger.info(f"[tier_metadata] tier={canonical} source={source} user={user_id}")
    return canonical
