"""LLM layer: token meter + retry policy + provider failover router।

DeepSeek Harness-এর `token-meter` + `llm-retry` (সর্বোচ্চ ৫ বার) প্যাটার্নের Python রূপ।
SupremeAI-এর বাস্তব জায়গা: apps/core/llm/llm_gateway/ (routing.py-এর fallback chain)
+ apps/core/finops/guard.py (budget check-এর সাথে একসাথে)।

আগের Phase-এ RoutingConfigStore (hot-reload) এসেছে policy.py-তে; এই module
তার ওপর runtime আচরণ যোগ করে: ব্যর্থ provider-এ retry → তারপর fallback chain।
প্রতি request-এ store.for_request() পড়া হয়, তাই config বদলালে পরের turn থেকেই কার্যকর।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1: default ON —
#     explicitly "0/false/no/off" না দিলে failover চালু থাকে (লেখা-কিন্তু-off ফিচার আর অন্ধকারে নয়)। ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_LLM_FAILOVER_ENABLED"


def _feature_enabled() -> bool:
    # বাংলা: default ON (audit P1) — শুধু explicit off ("0/false/no/off") বন্ধ করে।
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Optional, Protocol

from core.knowledge.context_compaction import estimate_tokens
from core.policy.capability_seam import RoutingConfigStore


@dataclass
class UsageRecord:
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    ok: bool


class TokenMeter:
    """Per-provider/model টোকেন হিসাব ও budget — FinOps guard-এর সাথে জোড়া লাগবে।"""

    def __init__(self, budget_tokens: int | None = None):
        self.budget_tokens = budget_tokens
        self.records: list[UsageRecord] = []

    def record(self, provider: str, model: str, prompt: str, completion: str, ok: bool = True) -> UsageRecord:
        rec = UsageRecord(provider, model, estimate_tokens(prompt), estimate_tokens(completion), ok)
        self.records.append(rec)
        return rec

    @property
    def total_tokens(self) -> int:
        return sum(r.prompt_tokens + r.completion_tokens for r in self.records)

    def over_budget(self) -> bool:
        return self.budget_tokens is not None and self.total_tokens > self.budget_tokens

    def by_provider(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self.records:
            out[r.provider] = out.get(r.provider, 0) + r.prompt_tokens + r.completion_tokens
        return out


@dataclass
class RetryPolicy:
    max_attempts: int = 5  # dsh llm-retry-এর মতো সর্বোচ্চ ৫ চেষ্টা
    base_delay_s: float = 0.1
    backoff_factor: float = 2.0
    sleeper: Callable[[float], None] = time.sleep  # test-এ fake sleeper বসে (ঘুম নেই)

    def delays(self) -> list[float]:
        return [self.base_delay_s * (self.backoff_factor ** i) for i in range(max(0, self.max_attempts - 1))]


class ProviderAdapter(Protocol):
    name: str
    def complete(self, model: str, prompt: str) -> str:
        ...


class AllProvidersFailed(RuntimeError):
    def __init__(self, task: str, attempts: list[str]):
        super().__init__(f"task '{task}' সব provider-এ ব্যর্থ। চেষ্টা: {attempts}")
        self.attempts = attempts


@dataclass
class CompletionResult:
    text: str
    provider: str
    model: str
    attempts: list[str] = field(default_factory=list)


class FailoverRouter:
    """Fallback chain ধরে একে একে provider চেষ্টা; প্রতিটায় retry policy।"""

    def __init__(self, providers: dict[str, ProviderAdapter], config_store: RoutingConfigStore,
                 meter: TokenMeter | None = None, retry: RetryPolicy | None = None):
        self.providers = providers
        self.config_store = config_store
        self.meter = meter or TokenMeter()
        self.retry = retry or RetryPolicy()

    def complete(self, task: str, prompt: str) -> CompletionResult:
        cfg = self.config_store.for_request(task)  # hot-reload: প্রতি request-এ নতুন config
        chain: list[tuple[str, str]] = []
        primary = cfg.task_model_map.get(task)
        if primary:
            chain.append((primary, cfg.task_model_map.get(task, primary)))
        for model_id in cfg.fallback_chain:
            chain.append((model_id, model_id))
        # model_id-কে provider নাম হিসেবেই ধরা হচ্ছে (local prototype-এর সরলীকরণ;
        # বাস্তব repo-তে llm_gateway-এর provider registry এই mapping দেবে)
        attempts: list[str] = []
        delays = self.retry.delays()
        for provider_name, model in chain:
            adapter = self.providers.get(provider_name)
            if adapter is None:
                attempts.append(f"{provider_name}:no-adapter")
                continue
            for attempt in range(self.retry.max_attempts):
                attempts.append(f"{provider_name}#{attempt + 1}")
                try:
                    text = adapter.complete(model, prompt)
                except Exception:
                    self.meter.record(provider_name, model, prompt, "", ok=False)
                    if self.meter.over_budget():
                        raise RuntimeError("token budget শেষ — আর চেষ্টা করা হবে না") from None
                    if attempt < len(delays):
                        self.retry.sleeper(delays[attempt])
                    continue
                self.meter.record(provider_name, model, prompt, text, ok=True)
                return CompletionResult(text=text, provider=provider_name, model=model, attempts=attempts)
        raise AllProvidersFailed(task, attempts)
