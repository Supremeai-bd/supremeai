"""একক মডেল-রাউটার API (#1100 ফেজ ২) — strategy-delegation facade।

বাংলা মন্তব্য: ইস্যুর প্রস্তাবিত হাইব্রিডের প্রথম স্তর — দশটি রাউটারের ভিতরে
একটি প্রবেশদ্বার। এই ফেজে সিদ্ধান্ত ফেরত দেয় ফেজ ১-এর ক্যানোনিক্যাল স্কিমায়
(CanonicalRoutingDecision) — পাঁচ ডোমেইনের সিদ্ধান্ত এখন এক ভাষায় তুলনাযোগ্য।
বিদ্যমান রাউটার-ক্লাসগুলো অক্ষত — এই facade তাদের delegate করে; কোনো কল-সাইট
ভাঙে না (আচরণ-পরিবর্তন শূন্য; কল-সাইট migration ফেজ ৩)।

স্ট্র্যাটেজি-ব্যাকিং (সৎ):
  • cheapest     → EconomicRouter.estimate_cost (খরচ-নীতি; রেজিস্ট্রি inject-যোগ্য)
  • best_quality → quality_score সর্বোচ্চ (নির্ধারণযোগ্য tie-break)
  • adaptive     → AdaptiveModelRouter.route_task (epsilon-greedy bandit)
  • fastest      → এখনো ব্যাকড নয় (performance_aware_router-এর প্যারিটি-প্রমাণ
                   migration ফেজ ৩-এ) — সৎ RoutingStrategyNotBacked ছাড়া কোনো
                   ভুয়া সিদ্ধান্ত নয়।
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from core.contracts.routing_decision import CanonicalRoutingDecision, ROUTING_STRATEGIES
from core.intelligence.adaptive_model_router import AdaptiveModelRouter, ModelProfile
from core.optimization.economic_optimizer import EconomicRouter, ModelConfig


class RoutingStrategy(StrEnum):
    """ইউনিফায়েড রাউটিং-স্ট্র্যাটেজি — phase-1 union-vocabulary-র উপসেট।"""

    CHEAPEST = "cheapest"
    FASTEST = "fastest"
    BEST_QUALITY = "best_quality"
    ADAPTIVE = "adaptive"


class RoutingStrategyNotBacked(RuntimeError):
    """স্ট্র্যাটেজি জানা কিন্তু এখনো ব্যাকড নয় — সৎ ব্যর্থতা, ভুয়া সিদ্ধান্ত নয়।"""


class EmptyModelRegistry(RuntimeError):
    """রেজিস্ট্রি খালি — সৎ ব্যর্থতা (নীরব default-মডেল নয়)।"""


@dataclass
class UnifiedModelRouter:
    """একক প্রবেশদ্বার: strategy → নীতি-রাউটার → ক্যানোনিক্যাল সিদ্ধান্ত।

    `registry` কলার-ইনজেক্টেড (name → ModelConfig): global MODEL_REGISTRY-র
    CI-নিরাপদ খালি-ডিফল্টের উপর নির্ভর না করে explicit SSOT।
    """

    registry: dict[str, ModelConfig]
    economic: EconomicRouter | None = None
    adaptive: AdaptiveModelRouter | None = None

    def __post_init__(self) -> None:
        self.economic = self.economic or EconomicRouter()

    async def route(
        self,
        prompt: str,
        *,
        strategy: RoutingStrategy | str = RoutingStrategy.ADAPTIVE,
        category: str = "general",
        quality_floor: float = 0.0,
        budget_usd: float | None = None,
        confidence_score: float = 90.0,
        time_ms: int | None = None,
    ) -> CanonicalRoutingDecision:
        strat = RoutingStrategy(strategy)
        if strat is RoutingStrategy.CHEAPEST:
            return self._route_cheapest(prompt, quality_floor, budget_usd)
        if strat is RoutingStrategy.BEST_QUALITY:
            return self._route_best_quality(quality_floor)
        if strat is RoutingStrategy.ADAPTIVE:
            return self._route_adaptive(category, confidence_score)
        raise RoutingStrategyNotBacked(
            "strategy 'fastest' এখনো ব্যাকড নয় — performance_aware_router-এর "
            "প্যারিটি-প্রমাণ migration ফেজ ৩-এ (#1100); সৎ ব্যর্থতা, ভুয়া সিদ্ধান্ত নয়।"
        )

    # ── cheapest: খরচ-নীতি (EconomicRouter-এর estimate_cost ব্যবহার করে) ──
    def _route_cheapest(
        self, prompt: str, quality_floor: float, budget_usd: float | None
    ) -> CanonicalRoutingDecision:
        viable = [m for m in self.registry.values() if m.quality_score >= quality_floor]
        if not viable:
            raise EmptyModelRegistry(
                f"quality_floor={quality_floor} পার করা কোনো মডেল রেজিস্ট্রিতে নেই — সৎ ব্যর্থতা।"
            )
        priced = sorted(
            ((self.economic.estimate_cost(prompt, m), m) for m in viable),
            key=lambda pair: (pair[0], pair[1].name),  # tie → নাম-ক্রম (নির্ধারণযোগ্য)
        )
        cost, chosen = priced[0]
        unaffordable = budget_usd is not None and cost > budget_usd
        return CanonicalRoutingDecision(
            strategy="cheapest",
            model=chosen.name,
            provider=chosen.provider,
            tier=chosen.tier,
            reason=(
                f"lowest estimated cost ${cost:.6f} among {len(viable)} viable models "
                f"(quality_floor={quality_floor})"
            ),
            estimated_cost_usd=cost,
            details={
                "action": "reject" if unaffordable else "optimal",
                "unaffordable": unaffordable,
                "budget_usd": budget_usd,
                "candidates": [m.name for _, m in priced],
            },
        )

    # ── best_quality: গুণ-নীতি ──
    def _route_best_quality(self, quality_floor: float) -> CanonicalRoutingDecision:
        viable = [m for m in self.registry.values() if m.quality_score >= quality_floor]
        if not viable:
            raise EmptyModelRegistry(
                f"quality_floor={quality_floor} পার করা কোনো মডেল রেজিস্ট্রিতে নেই — সৎ ব্যর্থতা।"
            )
        best = sorted(viable, key=lambda m: (-m.quality_score, m.name))[0]
        return CanonicalRoutingDecision(
            strategy="best_quality",
            model=best.name,
            provider=best.provider,
            tier=best.tier,
            reason=f"highest quality_score {best.quality_score:.2f} meeting floor {quality_floor}",
            details={
                "candidates": [m.name for m in sorted(viable, key=lambda m: (-m.quality_score, m.name))],
            },
        )

    # ── adaptive: bandit-নীতি (AdaptiveModelRouter delegate) ──
    def _route_adaptive(self, category: str, confidence_score: float) -> CanonicalRoutingDecision:
        if self.adaptive is None:
            raise EmptyModelRegistry("AdaptiveModelRouter সংযুক্ত নেই — সৎ ব্যর্থতা।")
        decision = self.adaptive.route_task(category, confidence_score=confidence_score)
        canonical = decision.to_canonical()
        # বাংলা: adaptive-সিদ্ধান্ত নির্ধারণযোগ্য key-তেও তুলনাযোগ্য (ফেজ ১ চুক্তি)।
        assert canonical.strategy in ROUTING_STRATEGIES
        return canonical
