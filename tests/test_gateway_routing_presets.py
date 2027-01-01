"""Operator routing-policy presets (eco / max / test) — Decepticon #1 leftover.

বাংলা: routing_policy.example.json দীর্ঘদিন অবসৃত v0 schema-তে ছিল
(version/providers/routes) — বর্তমান parser (gateway-routing/1) তা
প্রত্যাখ্যান করে। এখন তিনটি preset file বর্তমান schema-তে: eco
(routing_policy.example.json, free-first), max (quality-first), test
(web-only smoke)। এই suite প্রমাণ করে: প্রতিটি preset fail-closed parser
দিয়ে empty env-এও parse হয়, chain ordering preset doctrine মেনে চলে,
boot-time credential filtering (#2993) preset-এর সাথে compose করে, আর
schema.json parser SSOT (ALLOWED_PROVIDERS / CONFIG_SCHEMA_VERSION) থেকে
drift করে না।
"""

from __future__ import annotations

import json
from pathlib import Path

from gateway.config import (
    ALLOWED_PROVIDERS,
    CONFIG_SCHEMA_VERSION,
    Endpoint,
    parse_routing_policy,
)

CONFIG_DIR = Path(__file__).resolve().parent.parent / "apps" / "gateway" / "config"

ECO_FILE = "routing_policy.example.json"
MAX_FILE = "routing_policy.max.example.json"
TEST_FILE = "routing_policy.test.example.json"
PRESET_FILES = (ECO_FILE, MAX_FILE, TEST_FILE)


def _load(name: str) -> dict:
    return json.loads((CONFIG_DIR / name).read_text(encoding="utf-8"))


def _chain(doc: dict) -> list[dict]:
    return doc["chains"]["auto"]


# --------------------------------------------------------------- parseability


def test_each_preset_parses_with_empty_env():
    for name in PRESET_FILES:
        cfg = parse_routing_policy(_load(name), env={})
        assert cfg.default_chain == "auto", name


def test_preset_schema_versions_match_parser():
    for name in PRESET_FILES:
        assert _load(name)["schema_version"] == CONFIG_SCHEMA_VERSION, name


# ------------------------------------------------------------- preset doctrine


def test_eco_preset_is_free_first():
    chain = _chain(_load(ECO_FILE))
    providers = [ep["provider"] for ep in chain]
    assert providers[0] == "web"  # relay first: always available, zero cost
    # বাংলা (#3292): Groq-এ free-tier chat মডেল নেই (llama-3.1-8b-instant বন্ধ 2026-08-16) — ECO তাই
    # gemini → openrouter ক্রমে, আর OpenRouter ধাপ শুধু :free মডেল (account-এ credit নেই)।
    assert "groq" not in providers
    assert providers.index("gemini") < providers.index("openrouter")
    assert all(ep["model"].endswith(":free") for ep in chain if ep["provider"] == "openrouter")
    assert "anthropic" not in providers  # premium stays out of the eco lane


def test_max_preset_is_quality_first_with_relay_tail():
    chain = _chain(_load(MAX_FILE))
    assert chain[0]["provider"] == "anthropic"
    assert "sonnet" in chain[0]["model"]
    assert chain[-1] == {"provider": "web", "model": "gemini"}  # never empty


def test_test_preset_is_single_web_endpoint():
    chain = _chain(_load(TEST_FILE))
    assert chain == [{"provider": "web", "model": "gemini"}]


def test_rate_limit_ordering_test_lt_eco_lt_max():
    limits = {
        name: parse_routing_policy(_load(name), env={}).rate_limit_max_requests
        for name in PRESET_FILES
    }
    assert limits[TEST_FILE] < limits[ECO_FILE] < limits[MAX_FILE]


# ---------------------------------------------- boot filtering composes (#2993)


def test_empty_env_filtering_per_preset():
    eco = parse_routing_policy(_load(ECO_FILE), env={})
    # Only the always-credentialed web relay survives; the rest is recorded.
    assert eco.chain_for("auto") == (Endpoint(provider="web", model="gemini"),)
    skipped = {ep.provider for ep in eco.skipped_endpoints}
    assert {"gemini", "deepseek", "openrouter"} <= skipped

    max_cfg = parse_routing_policy(_load(MAX_FILE), env={})
    # Web tail keeps the max chain partially credentialed, not "uncredentialed".
    assert max_cfg.chain_for("auto")[-1] == Endpoint(provider="web", model="gemini")
    assert "auto" not in max_cfg.uncredentialed_chains

    test_cfg = parse_routing_policy(_load(TEST_FILE), env={})
    assert test_cfg.chain_for("auto") == (Endpoint(provider="web", model="gemini"),)
    assert test_cfg.uncredentialed_chains == ()


def test_credentialed_provider_survives_in_eco():
    cfg = parse_routing_policy(_load(ECO_FILE), env={"OPENROUTER_API_KEY": "sk-or-v1-valid-enough-key"})
    chain = cfg.chain_for("auto")
    assert chain[0] == Endpoint(provider="web", model="gemini")
    assert chain[1] == Endpoint(provider="openrouter", model="nvidia/nemotron-3.5-lightning:free")


# --------------------------------------------------------------- key examples


def test_example_keys_use_catalog_types_and_narrow_budgets():
    catalog = json.loads((CONFIG_DIR / "api_key_types.json").read_text(encoding="utf-8"))
    catalog_types = set(catalog["types"])
    for name in PRESET_FILES:
        for meta in _load(name).get("api_keys", {}).values():
            if "key_type" in meta:
                assert meta["key_type"] in catalog_types, f"{name}: {meta['key_type']}"
    # Untyped demo stays untyped (mirrors the live readonly test key).
    test_meta = next(iter(_load(TEST_FILE)["api_keys"].values()))
    assert "key_type" not in test_meta

    # With its env present, the eco key loads at the preset's narrow budget.
    eco_cfg = parse_routing_policy(
        _load(ECO_FILE), env={"SUPREMEAI_API_KEY_EXAMPLE_ECO": "placeholder-value"}
    )
    eco_key = eco_cfg.api_keys["supremeai-key-example-eco-0001"]
    assert eco_key.key_type == "task-chat"
    assert eco_key.max_requests == 30

    # The max key declares no budget: the unified type's strict default applies.
    max_cfg = parse_routing_policy(
        _load(MAX_FILE), env={"SUPREMEAI_API_KEY_EXAMPLE_MAX": "placeholder-value"}
    )
    max_key = max_cfg.api_keys["supremeai-key-example-max-0001"]
    assert max_key.key_type == "unified"
    assert max_key.max_requests == catalog["types"]["unified"]["rate_limit"]["max_requests"]


# ------------------------------------------------------------------ docs/schema


def test_each_preset_comment_names_its_siblings():
    for name in PRESET_FILES:
        comment = _load(name)["_comment"]
        for sibling in PRESET_FILES:
            if sibling != name:
                assert sibling in comment, f"{name} _comment must reference {sibling}"


def test_schema_matches_parser_ssot():
    schema = _load("routing_policy.schema.json")
    assert set(schema["required"]) >= {"schema_version", "chains"}
    assert schema["properties"]["schema_version"]["const"] == CONFIG_SCHEMA_VERSION
    enum = schema["properties"]["chains"]["additionalProperties"]["items"]["properties"][
        "provider"
    ]["enum"]
    assert set(enum) == set(ALLOWED_PROVIDERS)
