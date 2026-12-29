"""Vendor-diverse AI review pool (owner, ২০২৬-১২-১১): শুধু gemini-নির্ভরতা নয় — আলাদা নির্মাতার স্বাধীন মত।"""

from __future__ import annotations

import json

import pytest

from ops.ci import ai_pr_review as review
from ops.ci import ai_review_panel as panel
from ops.ci import llm_vendor_pool as vp

POL = dict(review.DEFAULT_POLICY)
GEMINI = [{"name": "gemini", "key": f"g{i}", "model": m} for m in ("gemini-flash-lite-latest", "gemini-2.5-flash")
          for i in range(3)]


@pytest.mark.parametrize("provider,vendor", [
    ({"name": "gemini", "model": "gemini-2.5-flash"}, "google"),
    ({"name": "openrouter", "model": "google/gemma-3-27b-it:free"}, "google"),
    ({"name": "groq", "model": "llama-3.3-70b-versatile"}, "meta"),
    ({"name": "openrouter", "model": "meta-llama/llama-3.3-70b-instruct:free"}, "meta"),
    ({"name": "kilo", "model": "nvidia/nemotron-3.5-lightning:free"}, "nvidia"),
    ({"name": "nvidia", "model": "meta/llama-3.3-70b-instruct"}, "meta"),
    ({"name": "mistral", "model": "mistral-small-latest"}, "mistral"),
    ({"name": "cohere", "model": "command-r-08-2024"}, "cohere"),
    ({"name": "openai", "model": "gpt-4o-mini"}, "openai"),
    ({"name": "supremeai", "model": "auto"}, "supremeai"),
])
def test_vendor_is_the_model_maker_not_the_router(provider, vendor):
    assert vp.vendor_of(provider) == vendor


def test_round_robin_puts_every_vendor_before_a_second_gemini_and_rotates_by_pr():
    pool = GEMINI + [{"name": "groq", "model": "llama-3.3-70b-versatile"},
                     {"name": "kilo", "model": "nvidia/nemotron-3.5-lightning:free"}]
    first = [vp.vendor_of(p) for p in vp.diversify(pool, 0)][:3]
    assert sorted(first) == ["google", "meta", "nvidia"]
    starts = {vp.vendor_of(vp.diversify(pool, seed)[0]) for seed in range(3)}
    assert starts == {"google", "meta", "nvidia"}  # বাংলা: load সব vendor-এ ছড়ায়


def _caller(verdicts, calls):
    def call(provider, prompt):
        calls.append(provider["model"])
        answer = verdicts.get(vp.vendor_of(provider))
        return json.dumps(answer) if answer else None
    return call


def test_second_opinion_comes_from_another_vendor_not_another_gemini():
    calls: list[str] = []
    pool = vp.diversify(GEMINI + [{"name": "groq", "model": "llama-3.3-70b-versatile"}], 0)
    doubt = {"recommendation": "REVIEW", "value": 45, "security_risk": 10}
    votes = panel.ask_panel("p", POL, pool, set(), _caller({"google": doubt, "meta": doubt}, calls),
                            review.verifier.parse_llm_verdict, vp.vendor_of)
    makers = [vp.vendor_of({"model": m.split("/", 1)[1]}) for _, m in votes]
    assert sorted(makers[:2]) == ["google", "meta"]  # বাংলা: দ্বিতীয় মত অন্য নির্মাতার
    assert len(votes) == 3  # বাংলা: vendor শেষ হলে তবেই একই vendor-এর আলাদা model (panel_size পর্যন্ত)


def test_a_dead_vendor_is_skipped_after_two_failures_while_others_remain():
    calls: list[str] = []
    pool = vp.diversify(GEMINI + [{"name": "groq", "model": "llama-3.3-70b-versatile"},
                                  {"name": "groq", "model": "llama-3.1-70b"}], 0)
    ok = {"recommendation": "MERGE", "value": 90, "security_risk": 0}
    votes = panel.ask_panel("p", dict(POL, panel_escalate=False, panel_size=2), pool, set(),
                            _caller({"meta": ok}, calls), review.verifier.parse_llm_verdict, vp.vendor_of)
    assert sum(1 for m in calls if m.startswith("gemini")) == 2  # বাংলা: মৃত vendor-এ ২ বারের বেশি নয়
    assert [m for _, m in votes] == ["groq/llama-3.3-70b-versatile", "groq/llama-3.1-70b"]


def test_single_vendor_pool_still_escalates_to_a_distinct_model():
    calls: list[str] = []
    doubt = {"recommendation": "REVIEW", "value": 45, "security_risk": 10}
    votes = panel.ask_panel("p", POL, vp.diversify(GEMINI, 0), set(), _caller({"google": doubt}, calls),
                            review.verifier.parse_llm_verdict, vp.vendor_of)
    assert len({m for _, m in votes}) == len(votes) >= 2


def test_cohere_lane_removed_from_review_pool(monkeypatch):
    # বাংলা (decontamination): cohere-এর zero-signal REVIEW vote panel label দূষিত করত
    # (run#8 research) — direct lane নেই, catalog থেকেও cohere vendor বাছা হয় না।
    assert "cohere" not in vp.EXTRA_FAMILIES
    assert "cohere" in vp.PANEL_EXCLUDED_VENDORS
    zero = {"prompt": "0", "completion": "0"}
    doc = {"data": [
        {"id": "cohere/command-r-08-2024:free", "pricing": zero, "context_length": 131072},
        {"id": "meta-llama/llama-3.3-70b-instruct:free", "pricing": zero, "context_length": 131072},
    ]}
    assert vp.free_models(doc) == ["meta-llama/llama-3.3-70b-instruct:free"]


def test_catalog_keeps_only_proven_free_large_chat_models_one_per_vendor():
    zero = {"prompt": "0", "completion": "0"}
    doc = {"data": [
        {"id": "meta-llama/llama-3.3-70b-instruct:free", "pricing": zero, "context_length": 131072},
        {"id": "meta-llama/llama-3.2-3b-instruct:free", "pricing": zero, "context_length": 131072},
        {"id": "qwen/qwen3-coder:free", "pricing": zero, "context_length": 262144},
        {"id": "qwen/qwen2.5-vl-72b-instruct:free", "pricing": zero, "context_length": 131072},
        {"id": "deepseek/deepseek-chat-v3.1:free", "pricing": dict(zero, request="0.01"), "context_length": 163840},
        {"id": "openai/gpt-4o", "pricing": {"prompt": "0.000005", "completion": "0.00001"}},
        {"id": "nvidia/nemotron-3.5-lightning:free", "pricing": zero, "context_length": 8000},
        {"id": "openrouter/free", "pricing": zero},
    ]}
    assert vp.free_models(doc) == ["qwen/qwen3-coder:free", "meta-llama/llama-3.3-70b-instruct:free"]


def test_expand_adds_infisical_providers_and_catalog_models_and_fails_open(monkeypatch):
    for name in list(vp.os.environ):
        if name.split("_")[0] in {"KILO", "CEREBRAS", "SAMBANOVA", "NVIDIA", "COHERE", "HF", "HUGGINGFACE",
                                  "TOGETHER", "EVALUATOR", "OPENROUTER"}:
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KILO_API_KEY", "k1")
    monkeypatch.setenv("CEREBRAS_API_KEY", "c1")
    doc = {"data": [{"id": "z-ai/glm-4.5-air:free", "pricing": {"prompt": "0", "completion": "0"}}]}
    pool = vp.expand([{"name": "gemini", "key": "g", "model": "gemini-2.5-flash"}], fetch=lambda base, key: doc)
    vendors = {vp.vendor_of(p) for p in pool}
    assert {"google", "meta", "zhipu"} <= vendors
    kilo = [p for p in pool if p["name"] == "kilo"]
    assert kilo and all(p["url"].endswith("/chat/completions") and p["key"] == "k1" for p in kilo)

    def broken(base, key):
        raise OSError("down")

    assert len(vp.expand([], fetch=broken)) == 1  # বাংলা: catalog নেই → শুধু static (cerebras)


def test_env_example_key_aliases_and_base_url_overrides_are_honoured(monkeypatch):
    for name in list(vp.os.environ):
        if name.split("_")[0] in {"KILO", "CEREBRAS", "SAMBANOVA", "NVIDIA", "COHERE", "HF", "HUGGINGFACE",
                                  "TOGETHER", "EVALUATOR", "OPENROUTER"}:
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HUGGINGFACE_TOKEN", "h1")
    monkeypatch.setenv("TOGETHER_AI_API_KEY", "t1")
    monkeypatch.setenv("KILO_API_KEY_8", "k8")  # বাংলা: vault-এ KILO_API_KEY_2.._8
    monkeypatch.setenv("KILO_BASE_URL", "https://kilo.example/api/")
    monkeypatch.setenv("KILO_MODEL", "qwen/qwen3-coder:free")
    pool = vp.expand([], fetch=lambda base, key: (_ for _ in ()).throw(OSError(base)))
    by = {p["name"]: p for p in pool}
    assert by["huggingface"]["key"] == "h1" and by["together"]["key"] == "t1"
    assert by["kilo"]["url"] == "https://kilo.example/api/chat/completions" and by["kilo"]["model"] == "qwen/qwen3-coder:free"
