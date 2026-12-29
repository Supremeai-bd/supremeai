# backend/core/llm/llm_gateway/train_lane.py
"""Training-lane key pool + budget — serving ও brain-train quota চিরকাল আলাদা (#2596 E4).

বাংলা: Tiny AI Brain-এর distill/teacher কল যদি serving-এর key pool থেকে
চলে, ঠিক সেই মুহূর্তে 429-ধস ফিরে আসে — brain-train সার্ভিং-এর quota খেয়ে
ফেলে। তাই train lane-এর নিয়ম:

* **আলাদা key** — train কল শুধু `SUPREMEAI_TRAIN_PROVIDER_KEY_<PROVIDER>`
  (বা `SUPREMEAI_TRAIN_<PROVIDER>_API_KEY`) env থেকে per-call key পায়;
  serving pool-এ **কখনো ফলব্যাক করে না** — key না থাকলে সৎ deny।
* **আলাদা budget** — `TrainLaneBudget` ফিক্সড-উইন্ডো কাউন্টার
  (SUPREMEAI_TRAIN_BUDGET_CALLS, ডিফল্ট ৩০ / SUPREMEAI_TRAIN_BUDGET_WINDOW_S,
  ডিফল্ট ৩৬০০s); window শেষ হলে কাউন্টার রিসেট।
* **Honest deny** — key/বাজেট শেষ হলে `TrainLaneError` raise হয়; কলার
  (acompletion chain) সেই model skip করে এবং পুরো chain শেষে সৎ ব্যর্থতা
  দেয় — নীরবে serving key ধরে নেওয়া নিষিদ্ধ।

Pure stdlib + asyncio (litellm-মুক্ত), `LLMGateway`-এর per-call api_key
প্যারামিটার পথেই বসে (os.environ injection নিষিদ্ধ — litellm_runtime
doctrine অটুট)।
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Dict, Optional, Tuple

_BUDGET_CALLS_ENV = "SUPREMEAI_TRAIN_BUDGET_CALLS"
_BUDGET_WINDOW_ENV = "SUPREMEAI_TRAIN_BUDGET_WINDOW_S"
_DEFAULT_BUDGET_CALLS = 30
_DEFAULT_BUDGET_WINDOW_S = 3600.0


class TrainLaneError(RuntimeError):
    """Honest deny from the training lane (no key / budget exhausted).

    বাংলা: এই error ধরা মানে "train lane বন্ধ" — caller এখন হয় পরের model
    চেষ্টা করবে, নয় সৎ ব্যর্থতা দেখাবে; serving key-তে fallback নিষিদ্ধ।
    """


def _train_key_envs(provider: str) -> Tuple[str, str]:
    p = (provider or "").strip().upper()
    return (f"SUPREMEAI_TRAIN_PROVIDER_KEY_{p}", f"SUPREMEAI_TRAIN_{p}_API_KEY")


def resolve_train_key(provider: str) -> str:
    """Per-call train key for `provider`; raises TrainLaneError when unset.

    বাংলা: key-টা একবার পড়ে cache করি না — env রোটেট করলে পরের কলই নতুন
    মান দেখে (vault rotation-friendly), আর cost হলো একটা dict lookup।
    """
    for env_name in _train_key_envs(provider):
        value = os.environ.get(env_name, "").strip()
        if value:
            return value
    raise TrainLaneError(
        f"train lane has no key for provider {provider!r} — set "
        f"{_train_key_envs(provider)[0]} (a #2596 E4 train-typed key); "
        "serving keys are never used for training"
    )


class TrainLaneBudget:
    """Fixed-window call budget for the training lane (per provider window).

    বাংলা: per-provider window — gemini-র teacher ডাক আর groq-এর teacher ডাক
    আলাদা bucket-এ গোনে, যাতে এক provider-এর ট্রেনিং অন্যটার শেখা আটকায় না।
    """

    def __init__(self, max_calls: int, window_s: float, clock=time.monotonic) -> None:
        if max_calls < 1:
            raise ValueError("max_calls must be >= 1")
        if window_s <= 0:
            raise ValueError("window_s must be > 0")
        self.max_calls = max_calls
        self.window_s = float(window_s)
        self._clock = clock
        self._lock = asyncio.Lock()
        self._window_start: float = self._clock()
        self._counts: Dict[str, int] = {}

    async def consume(self, provider: str) -> None:
        """Take one slot for `provider`; raise when the window is exhausted."""
        async with self._lock:
            now = self._clock()
            if now - self._window_start >= self.window_s:
                self._window_start = now
                self._counts.clear()
            used = self._counts.get(provider, 0)
            if used >= self.max_calls:
                reset_in = self.window_s - (now - self._window_start)
                raise TrainLaneError(
                    f"train-lane budget for {provider!r} exhausted "
                    f"({used}/{self.max_calls} calls in the {self.window_s:.0f}s window) — "
                    "brain training must not drain serving quota; "
                    f"retry after the window resets (~{max(0.0, reset_in):.0f}s)"
                )
            self._counts[provider] = used + 1

    def snapshot(self) -> Dict[str, Dict[str, float | int]]:
        """Honest view for logging/tests: per-provider usage in this window."""
        return {
            provider: {"calls": count, "max": self.max_calls}
            for provider, count in self._counts.items()
        }


_BUDGET: Optional[TrainLaneBudget] = None


def _budget() -> TrainLaneBudget:
    """Process-wide budget (lazy; env-tunable until first use)."""
    global _BUDGET
    if _BUDGET is None:
        try:
            max_calls = int(os.getenv(_BUDGET_CALLS_ENV, "").strip() or _DEFAULT_BUDGET_CALLS)
        except ValueError:
            max_calls = _DEFAULT_BUDGET_CALLS
        if max_calls < 1:
            max_calls = _DEFAULT_BUDGET_CALLS
        try:
            window_s = float(os.getenv(_BUDGET_WINDOW_ENV, "").strip() or _DEFAULT_BUDGET_WINDOW_S)
        except ValueError:
            window_s = _DEFAULT_BUDGET_WINDOW_S
        if window_s <= 0:
            window_s = _DEFAULT_BUDGET_WINDOW_S
        _BUDGET = TrainLaneBudget(max_calls, window_s)
    return _BUDGET


async def acquire_train_key(provider: str) -> str:
    """Budget-checked train key for `provider` (raises TrainLaneError on deny).

    বাংলা: key resolve আগে, budget consume পরে — key না থাকলে budget-ও
    খরচ হয় না (হিসাব সৎ থাকে)।
    """
    key = resolve_train_key(provider)  # raises the honest no-key deny first
    await _budget().consume(provider)
    return key


def reset_for_tests() -> None:
    """Test isolation hook — fresh budget + cleared counters."""
    global _BUDGET
    _BUDGET = None
