"""#3292 — gateway-এর routing policy/registry-তে অবসরপ্রাপ্ত মডেল id থাকবে না।

বাংলা মন্তব্য: প্রোডাকশন chat 502-এর মূল কারণ ছিল chain-এর মৃত Groq মডেল (llama-3.1-8b-instant —
Groq free/developer tier-এ বন্ধ 2026-08-16) আর credit-হীন account-এ paid OpenRouter মডেল। core-এর
#1442 guard-এর গেটওয়ে-টুইন: import-free টেক্সট গার্ড, যাতে একই ভুল আর ফিরে না আসে।
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

GATEWAY = Path(__file__).resolve().parents[1]

#: provider নিজেই বন্ধ করে দিয়েছে (Groq deprecations; Google API) — verified 2027-01-02।
RETIRED_MODEL_IDS = (
    "llama-3.1-8b-instant",
    "llama-3.1-70b-versatile",
    "llama-3.3-70b-versatile",
    "gemini-2.0-flash",
)

POLICY_FILES = (
    GATEWAY / "routing_policy.json",
    GATEWAY / "config" / "routing_policy.example.json",
    GATEWAY / "config" / "routing_policy.max.example.json",
    GATEWAY / "config" / "routing_policy.test.example.json",
)


def _walk(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)
    elif isinstance(value, dict):
        for v in value.values():
            yield from _walk(v)


@pytest.mark.parametrize("path", POLICY_FILES, ids=lambda p: p.name)
def test_policy_files_have_no_retired_models(path):
    for text in _walk(json.loads(path.read_text(encoding="utf-8"))):
        for retired in RETIRED_MODEL_IDS:
            assert not text.lower().endswith(retired), f"{path.name}: retired {retired!r}"


def test_embedded_and_json_registry_mirror_and_are_live():
    from gateway.model_registry import DEFAULT_REGISTRY, build_registry

    json_registry = json.loads((GATEWAY / "model_registry.json").read_text(encoding="utf-8"))
    for retired in RETIRED_MODEL_IDS:
        assert retired not in {m.lower() for m in _walk(DEFAULT_REGISTRY)}, f"DEFAULT_REGISTRY: {retired}"
        assert retired not in {m.lower() for m in _walk(json_registry)}, f"model_registry.json: {retired}"
    for provider, cats in json_registry.items():
        if not provider.startswith("_"):
            assert build_registry()[provider] == cats, provider  # embedded seed == JSON SSOT


def test_runtime_auto_chain_is_free_first():
    """ECO doctrine: account-এ credit নেই, তাই OpenRouter ধাপ অবশ্যই :free মডেল।"""
    chain = json.loads((GATEWAY / "routing_policy.json").read_text(encoding="utf-8"))["chains"]["auto"]
    openrouter_steps = [step["model"] for step in chain if step["provider"] == "openrouter"]
    assert openrouter_steps, "auto chain-এ OpenRouter free ধাপ থাকতেই হবে"
    assert all(model.endswith(":free") for model in openrouter_steps), openrouter_steps
