"""ক্যানোনিক্যাল রাউটিং-সিদ্ধান্ত চুক্তি (#1100 ফেজ ১)।

বাংলা মন্তব্য: পাঁচটি রাউটার-ডোমেইন (economic, governance, intelligence,
adaptive-bandit, gateway-arbiter) প্রত্যেকের নিজস্ব RoutingDecision স্কিমা ছিল —
সিদ্ধান্ত তুলনা/অডিট অসম্ভব। এই মডিউল হলো SSOT projection: প্রতিটি ডোমেইন-ক্লাস
তার `to_canonical()` দিয়ে শেয়ার্ড কোর-স্কিমায় প্রজেক্ট করে (canonical_status.py-র
union-vocabulary রেসিপিতে)। ডোমেইন-ক্লাসগুলো অক্ষত — এটি যোগ, বদল নয়।

ফেজ ২ (#1100): স্ট্র্যাটেজি-ইউনিফিকেশন — এই স্কিমাই একক রাউটার API-র ভিত।
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# বাংলা মন্তব্য: union vocabulary — পাঁচ ডোমেইনের সিদ্ধান্ত-ধরনের মিলিত সেট।
ROUTING_STRATEGIES = (
    "cheapest",           # economic_optimizer (খরচ-নীতি)
    "fastest",            # performance_aware (লেটেন্সি-নীতি; ফেজ ২)
    "best_quality",       # advanced_model_router (ফেজ ২)
    "adaptive",           # adaptive_model_router (bandit)
    "governance",         # routing_tiers (টিয়ার-শাসন)
    "intelligence",       # intelligence control-plane (tier/classification/budget)
    "stealth-webhook",    # route_arbiter route_type
    "api-pool",           # route_arbiter route_type
)

# বাংলা মন্তব্য: legacy বানান → ক্যানোনিক্যাল (canonical_status.py-র রেসিপি)。
_STRATEGY_ALIASES: dict[str, str] = {
    "economic": "cheapest",
    "cost": "cheapest",
    "performance": "fastest",
    "latency": "fastest",
    "quality": "best_quality",
    "tiered": "governance",
    "tier": "governance",
    "bandit": "adaptive",
    "epsilon_greedy": "adaptive",
    "arbiter": "api-pool",
}


def normalize_strategy(raw: Any) -> str:
    """যেকোনো legacy সিদ্ধান্ত-নাম → union-vocabulary-র ক্যানোনিক্যাল মান।

    অজানা মান হনেস্ট passthrough (lowercase) — নতুন ডোমেইন যোগ হলে এখানে
    alias যুক্ত হবে; কখনো exception নয় (fail-honest, canonical_status-চুক্তি)।
    """
    s = str(raw or "").strip().lower().replace(" ", "_").replace("-", "_")
    if not s:
        return "unknown"
    s = s.replace("__", "_")
    if s in _STRATEGY_ALIASES:
        return _STRATEGY_ALIASES[s]
    if s in {v for v in ROUTING_STRATEGIES} or s in {v.replace("-", "_") for v in ROUTING_STRATEGIES}:
        return s.replace("_", "-") if s.startswith(("stealth", "api")) else s
    return s


@dataclass(frozen=True)
class CanonicalRoutingDecision:
    """পাঁচ ডোমেইনের মিলিত কোর-স্কিমা — তুলনা/অডিটের একক ভাষা।

    সব ফিল্ড defaulted: প্রতিটি ডোমেইন যা জানে সেটাই ভরে, বাকি থাকে সৎ-ফাঁকা।
    `details` ডোমেইন-নির্দিষ্ট scalar বহন করে (ডোমেইন-অবজেক্ট মূল ক্লাসেই থাকে)।
    """

    decision_id: str = ""
    strategy: str = ""
    provider: str = ""
    model: str = ""
    tier: str = ""
    reason: str = ""
    estimated_cost_usd: float | None = None
    confidence: float | None = None
    timestamp: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def comparable_key(self) -> dict[str, Any]:
        """তুলনাযোগ্য কোর — দুই রাউটারের সিদ্ধান্ত side-by-side দেখানোর সর্বনিম্ন সেট।"""
        return {
            "strategy": self.strategy,
            "provider": self.provider,
            "model": self.model,
            "tier": self.tier,
            "estimated_cost_usd": self.estimated_cost_usd,
            "confidence": self.confidence,
        }
