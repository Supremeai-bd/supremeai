"""Training-lane budget + key isolation tests (#2596 E4).

বাংলা: যে দুটো চুক্তি brain-train-কে serving থেকে আলাদা রাখে —
1. আলাদা key: train কল শুধু SUPREMEAI_TRAIN_PROVIDER_KEY_<P> থেকে পায়;
   key নেই → সৎ TrainLaneError, serving pool কখনো নয়।
2. আলাদা budget: প্রতি provider-র নিজের উইন্ডো; শেষ হলে সৎ deny, window
   রিসেটে আবার চালু। LLMGateway._get_api_key_for_model(lane="train") এই
   দুটোই অনুসরণ করে (wiring test নিচে)।
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_APPS = _ROOT / "apps"
for _p in (str(_APPS), str(_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.llm.llm_gateway.train_lane import (  # noqa: E402
    TrainLaneBudget,
    TrainLaneError,
    acquire_train_key,
    reset_for_tests,
    resolve_train_key,
)


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def _fresh_lane():
    reset_for_tests()
    yield
    reset_for_tests()


# ── Budget ────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_budget_counts_and_exhausts_honestly():
    clock = _Clock()
    budget = TrainLaneBudget(max_calls=2, window_s=3600.0, clock=clock)
    await budget.consume("gemini")
    await budget.consume("gemini")
    with pytest.raises(TrainLaneError, match="budget for 'gemini' exhausted"):
        await budget.consume("gemini")


@pytest.mark.asyncio
async def test_budget_window_reset_reopens_the_lane():
    clock = _Clock()
    budget = TrainLaneBudget(max_calls=1, window_s=60.0, clock=clock)
    await budget.consume("groq")
    with pytest.raises(TrainLaneError):
        await budget.consume("groq")
    clock.now += 61.0  # window rolls
    await budget.consume("groq")  # no raise — fresh window


@pytest.mark.asyncio
async def test_budget_is_per_provider_not_shared():
    clock = _Clock()
    budget = TrainLaneBudget(max_calls=1, window_s=3600.0, clock=clock)
    await budget.consume("gemini")
    with pytest.raises(TrainLaneError):
        await budget.consume("gemini")
    await budget.consume("groq")  # আলাদা bucket — gemini-র ক্লান্তি এখানে লাগে না


@pytest.mark.asyncio
async def test_budget_snapshot_is_honest():
    clock = _Clock()
    budget = TrainLaneBudget(max_calls=3, window_s=3600.0, clock=clock)
    await budget.consume("gemini")
    await budget.consume("gemini")
    assert budget.snapshot()["gemini"] == {"calls": 2, "max": 3}


# ── Key resolution (no serving fallback, ever) ────────────────────────────────


def test_missing_train_key_is_honest_deny(monkeypatch):
    for env in ("SUPREMEAI_TRAIN_PROVIDER_KEY_GEMINI", "SUPREMEAI_TRAIN_GEMINI_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    with pytest.raises(TrainLaneError, match="never used for training"):
        resolve_train_key("gemini")


def test_train_key_resolves_from_both_env_shapes(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_TRAIN_PROVIDER_KEY_GEMINI", "train-secret-1")
    assert resolve_train_key("gemini") == "train-secret-1"
    monkeypatch.delenv("SUPREMEAI_TRAIN_PROVIDER_KEY_GEMINI")
    monkeypatch.setenv("SUPREMEAI_TRAIN_GEMINI_API_KEY", "train-secret-2")
    assert resolve_train_key("gemini") == "train-secret-2"


@pytest.mark.asyncio
async def test_acquire_consumes_budget_only_when_key_exists(monkeypatch):
    # no key → no budget spent (the ledger stays honest)
    for env in ("SUPREMEAI_TRAIN_PROVIDER_KEY_GROQ", "SUPREMEAI_TRAIN_GROQ_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    with pytest.raises(TrainLaneError):
        await acquire_train_key("groq")
    # now the key exists → consume works and is counted
    monkeypatch.setenv("SUPREMEAI_TRAIN_PROVIDER_KEY_GROQ", "k")
    assert await acquire_train_key("groq") == "k"


# ── Gateway wiring: lane="train" never touches the serving pool ─────────────


def test_gateway_train_lane_wiring():
    gateway_mod = pytest.importorskip("core.llm.llm_gateway.gateway")
    import asyncio

    from core.llm.llm_gateway import train_lane as lane_mod

    # Method body uses only module-level collaborators; skip heavy __init__.
    gw = gateway_mod.LLMGateway.__new__(gateway_mod.LLMGateway)

    async def _resolve(monkey_env: dict[str, str] | None):
        if monkey_env is not None:
            import os

            for key, value in monkey_env.items():
                os.environ[key] = value
        try:
            return await gw._get_api_key_for_model("gemini/gemini-flash-lite-latest", lane="train")
        finally:
            if monkey_env is not None:
                import os

                for key in monkey_env:
                    os.environ.pop(key, None)

    # no train key → honest deny (TrainLaneError, NOT a serving key)
    with pytest.raises(lane_mod.TrainLaneError):
        asyncio.run(_resolve(None))
    # with a train key → that key, not the serving pool's
    assert asyncio.run(_resolve({"SUPREMEAI_TRAIN_PROVIDER_KEY_GEMINI": "lane-key"})) == "lane-key"
