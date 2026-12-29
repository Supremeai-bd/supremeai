#!/usr/bin/env python3
"""Vendor-diverse LLM pool for the advisory AI PR review (owner request, 2026-12-11).

বাংলা: আগে pool-এর ক্রম ছিল gemini-প্রথম (অনেক key × ২টা model), আর panel "আলাদা model" গুনত — ফলে প্রথম রায়
gemini-flash-lite, দ্বিতীয় মত gemini-2.5-flash: একই কোম্পানির দুই model, স্বাধীন মত নয়; gemini-র quota বা
outage হলে পুরো review নির্ভরশীল। এখন:

* **vendor = model-এর নির্মাতা** (google, meta, nvidia, qwen, deepseek, mistral, openai, cohere …) — provider নয়।
  তাই openrouter/kilo-র মাধ্যমে আসা `google/gemma` ও gemini-কে একই vendor ধরা হয়।
* **round-robin**: প্রতি vendor-এর প্রথম entry আগে, তারপর দ্বিতীয় …; শুরুর vendor PR নম্বর দিয়ে ঘোরে →
  load সব provider-এ ছড়ায়, কোনো একটার উপর নির্ভরতা নেই।
* **আরও provider**: Infisical-এ থাকা kilo / cerebras / sambanova / nvidia / cohere / huggingface / together
  key-ও pool-এ (নাম `.env.example` থেকে; `<FAMILY>_BASE_URL` ও model env override মানে)।
* **aggregator catalog (adaptive, hardcode নয়)**: openrouter ও kilo-র `/models` থেকে শুধু প্রমাণিত-ফ্রি
  (`:free` + সব price 0, gateway-র একই নিয়ম) model — প্রতি vendor-এর একটি। catalog না পেলে আগের মতোই চলে।
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

Provider = dict[str, str]

ALIASES = {"meta-llama": "meta", "mistralai": "mistral", "x-ai": "xai", "moonshotai": "moonshot", "z-ai": "zhipu",
           "thudm": "zhipu", "deepseek-ai": "deepseek", "nv-mistralai": "mistral", "nousresearch": "nous"}
KEYWORDS = (("gemini", "google"), ("gemma", "google"), ("llama", "meta"), ("gpt", "openai"), ("claude", "anthropic"),
            ("deepseek", "deepseek"), ("mistral", "mistral"), ("mixtral", "mistral"), ("codestral", "mistral"),
            ("devstral", "mistral"), ("command", "cohere"), ("qwen", "qwen"), ("nemotron", "nvidia"),
            ("grok", "xai"), ("kimi", "moonshot"), ("glm", "zhipu"))
# বাংলা: (ডিফল্ট base URL, key env-গুলো, model env-গুলো, ডিফল্ট model)। নাম `.env.example`-এর canonical ও
# "Infisical prod vault keys" অংশ থেকে (যেমন KILO_API_KEYS + KILO_API_KEY_2.._8, COHERE_API_KEY_2/3, HF_TOKEN);
# endpoint gateway/service/providers/adapters.py-র সাথে এক। `<FAMILY>_BASE_URL` থাকলে সেটাই (KILO_BASE_URL …)।
# routing_policy.json অনুযায়ী মৃত bai/bynara/routeme আর পেইড moonshot/xai/anthropic/zai ইচ্ছাকৃতভাবে বাদ।
EXTRA_FAMILIES: dict[str, tuple[str, tuple[str, ...], tuple[str, ...], str]] = {
    "kilo": ("https://api.kilo.ai/api/gateway", ("KILO_API_KEY", "KILO_API_KEYS"), ("EVALUATOR_KILO_MODEL", "KILO_MODEL"),
             ""),  # বাংলা: model catalog থেকে (প্রতি vendor একটি ফ্রি model)
    "cerebras": ("https://api.cerebras.ai/v1", ("CEREBRAS_API_KEY", "CEREBRAS_API_KEYS"),
                 ("EVALUATOR_CEREBRAS_MODEL", "CEREBRAS_MODEL"), "llama-3.3-70b"),
    "sambanova": ("https://api.sambanova.ai/v1", ("SAMBANOVA_API_KEY", "SAMBANOVA_API_KEYS"),
                  ("EVALUATOR_SAMBANOVA_MODEL", "SAMBANOVA_MODEL"), "Meta-Llama-3.3-70B-Instruct"),
    "nvidia": ("https://integrate.api.nvidia.com/v1", ("NVIDIA_API_KEY", "NVIDIA_API_KEYS"),
               ("EVALUATOR_NVIDIA_MODEL", "NVIDIA_MODEL"), "meta/llama-3.3-70b-instruct"),
    # বাংলা (decontamination, 2026-12-29): cohere lane সরানো — Brain Refresh run#7/#8
    # dataset-এ cohere/command-r-08-2024 pure row 67/67-ই REVIEW (discriminative signal
    # শূন্য), আর 2-voter panel-এ tie-break strictest জেতে বলে cohere-এর constant-REVIEW
    # panel রায়কে REVIEW-তে টানত (#2988/#3023 — দুটোই পরে merged)। ফিরিয়ে আনতে এই entry
    # পুনঃযোগ করুন; catalog-সূত্রের cohere model-ও PANEL_EXCLUDED_VENDORS দিয়ে বাদ।
    "huggingface": ("https://router.huggingface.co/v1",
                    ("HF_API_KEY", "HF_API_KEYS", "HF_TOKEN", "HUGGINGFACE_TOKEN", "HUGGINGFACE_API_KEY"),
                    ("EVALUATOR_HF_MODEL",), "meta-llama/Llama-3.3-70B-Instruct"),
    "together": ("https://api.together.xyz/v1", ("TOGETHER_API_KEY", "TOGETHER_AI_API_KEY"),
                 ("EVALUATOR_TOGETHER_MODEL",), "meta-llama/Llama-3.3-70B-Instruct-Turbo-Free"),
}


def base_url(family: str) -> str:
    env = "HF_BASE_URL" if family == "huggingface" else f"{family.upper()}_BASE_URL"
    return os.environ.get(env, "").strip().rstrip("/") or EXTRA_FAMILIES[family][0]


EXCLUDED = {"auto", "default", "kilo-auto/free", "kilo-auto/efficient", "openrouter/free"}
# বাংলা: panel থেকে বাদ দেওয়া vendor — zero-signal voter (উপরে cohere কারণসহ)।
PANEL_EXCLUDED_VENDORS = {"cohere"}
SMALL_OR_SPECIAL = re.compile(r"(?:^|[-_/:.])(?:(?:\d|1\d)(?:\.\d+)?b)(?:$|[-_:.])|vision|-vl|embed|guard|tts|audio|image")
KEYS_PER_MODEL = 2  # বাংলা: catalog model প্রতি সর্বোচ্চ key — pool অযথা ফোলে না


def vendor_of(provider: Provider) -> str:
    """বাংলা: model-এর নির্মাতা — `vendor/model` slug-এ prefix, নইলে model নামের keyword, নইলে provider নাম।"""
    model = str(provider.get("model") or "").lower()
    if "/" in model:
        head = model.split("/", 1)[0]
        return ALIASES.get(head, head)
    return next((vendor for word, vendor in KEYWORDS if word in model), str(provider.get("name") or "").lower())


def diversify(providers: list[Provider], seed: int = 0) -> list[Provider]:
    """বাংলা: vendor-ভিত্তিক round-robin; শুরুর vendor `seed` (PR নম্বর) দিয়ে ঘোরে। প্রতি vendor-এর ভেতরের ক্রম অক্ষত।"""
    groups: dict[str, list[Provider]] = {}
    for provider in providers:
        groups.setdefault(vendor_of(provider), []).append(provider)
    order = list(groups)
    if order:
        cut = seed % len(order)
        order = order[cut:] + order[:cut]
    depth = max((len(items) for items in groups.values()), default=0)
    return [groups[v][i] for i in range(depth) for v in order if i < len(groups[v])]


def _keys(sources: tuple[str, ...]) -> list[str]:
    try:
        from apps.core.utils.api_key_resolver import iter_numbered_keys
    except ImportError:  # বাংলা: core ছাড়া চালালে শুধু base নাম
        def iter_numbered_keys(base: str) -> list[tuple[str, str]]:
            return [(base, os.environ.get(base, "").strip())]
    found: list[str] = []
    for source in sources:
        for _, raw in iter_numbered_keys(source):
            found += [t.strip() for t in str(raw).split(",") if t.strip() and t.strip() not in found]
    return found


def free_models(document: Any, limit: int = 6) -> list[str]:
    """বাংলা: catalog থেকে প্রমাণিত-ফ্রি, বড়, সাধারণ chat model — প্রতি vendor-এর একটি (বড় context আগে)।"""
    rows = document.get("data", []) if isinstance(document, dict) else []
    picked: dict[str, tuple[int, str]] = {}
    for item in rows if isinstance(rows, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        model, pricing = item["id"], item.get("pricing")
        if not model.endswith(":free") or model in EXCLUDED or SMALL_OR_SPECIAL.search(model.lower()):
            continue
        try:
            if not (isinstance(pricing, dict) and {"prompt", "completion"} <= pricing.keys()
                    and all(Decimal(str(p)) == 0 for p in pricing.values())):
                continue
        except InvalidOperation:
            continue
        context = int(item.get("context_length") or 0)
        if context and context < 32000:
            continue
        vendor = vendor_of({"model": model})
        if vendor in PANEL_EXCLUDED_VENDORS:
            continue
        if vendor not in picked or (context, model) > picked[vendor]:
            picked[vendor] = (context, model)
    return [model for _, model in sorted(picked.values(), reverse=True)][:limit]


def fetch_catalog(base: str, key: str) -> Any:
    req = urllib.request.Request(f"{base}/models", headers={"Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=8) as resp:  # nosec B310 - fixed https catalog URL (repo SSOT / env)
        return json.loads(resp.read().decode("utf-8"))


def expand(providers: list[Provider], fetch: Callable[[str, str], Any] = fetch_catalog) -> list[Provider]:
    """বাংলা: verifier-এর pool + অতিরিক্ত provider + aggregator-এর ফ্রি model (প্রতি vendor একটি)। ব্যর্থতায় fail-open।"""
    pool = list(providers)
    keys: dict[str, list[str]] = {}
    for item in pool:
        keys.setdefault(str(item.get("name")), []).append(str(item.get("key") or ""))
    for family, (_, sources, model_envs, default) in EXTRA_FAMILIES.items():
        found = _keys(sources)
        keys.setdefault(family, []).extend(found)
        model = next((os.environ[e].strip() for e in model_envs if os.environ.get(e, "").strip()), default)
        pool += [{"name": family, "key": k, "url": f"{base_url(family)}/chat/completions", "model": model,
                  "slot": family} for k in found if model]
    catalogs = {"openrouter": os.environ.get("OPENROUTER_BASE_URL", "").strip().rstrip("/") or
                "https://openrouter.ai/api/v1", "kilo": base_url("kilo")}
    for family, base in catalogs.items():
        usable = list(dict.fromkeys(k for k in keys.get(family, []) if k))
        if not usable:
            continue
        try:
            models = free_models(fetch(base, usable[0]))
        except Exception as exc:  # fail-open: catalog নেই → আগের pool
            print(f"::notice::{family} model catalog unavailable ({type(exc).__name__}); static pool only.")
            continue
        pool += [{"name": family, "key": k, "url": f"{base}/chat/completions", "model": m, "slot": f"{family}-catalog"}
                 for m in models for k in usable[:KEYS_PER_MODEL]]
    return pool
