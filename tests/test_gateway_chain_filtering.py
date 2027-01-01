"""Boot-time credentials-aware chain filtering (tiered-profile pattern).

বাংলা: provider-এর usable credential env-এ না থাকলে endpoint boot-এই chain
থেকে বাদ যায় (skipped_endpoints-এ record সহ) — runtime-এ doomed attempt +
failover hop নয়। সব endpoint uncredentialed হলে chain অপরিবর্তিত থাকে
(uncredentialed_chains-এ নাম ওঠে): boot ভাঙে না, কিন্তু misconfiguration
চুপচাপ থাকে না। Validity/shared-pool নিয়ম provider_chain-এর সাথে হুবহু এক
(adaptive_routing predicates), placeholder ও dedicated *_MONITOR key গোনা হয় না।
"""

from __future__ import annotations

import pytest
from gateway.config import (
    ConfigError,
    Endpoint,
    canonical_fixture,
    parse_routing_policy,
    provider_has_credentials,
)

GROQ_EP = Endpoint(provider="groq", model="openai/gpt-oss-20b")  # #3292: মৃত llama-3.1-8b-instant নয়
OPENAI_EP = Endpoint(provider="openai", model="gpt-4o-mini")
ANTHROPIC_EP = Endpoint(provider="anthropic", model="claude-sonnet-4-5")


def _parse(env: dict, chains: dict | None = None):
    doc = canonical_fixture()
    if chains is not None:
        doc["chains"] = chains
    return parse_routing_policy(doc, env=env)


def test_no_credentials_anywhere_keeps_chain_and_marks_uncredentialed():
    cfg = _parse({})
    assert cfg.chains["auto"] == (GROQ_EP, OPENAI_EP, ANTHROPIC_EP)
    assert cfg.skipped_endpoints == ()
    assert cfg.uncredentialed_chains == ("auto",)


def test_partial_credentials_filter_chain():
    cfg = _parse({"GROQ_API_KEY": "gsk-valid-enough-key"})
    assert cfg.chains["auto"] == (GROQ_EP,)
    assert cfg.skipped_endpoints == (OPENAI_EP, ANTHROPIC_EP)
    assert cfg.uncredentialed_chains == ()


def test_provider_override_env_credentializes():
    cfg = _parse({"SUPREMEAI_PROVIDER_KEY_ANTHROPIC": "sk-ant-valid-enough"})
    assert cfg.chains["auto"] == (ANTHROPIC_EP,)
    assert cfg.skipped_endpoints == (GROQ_EP, OPENAI_EP)


def test_plural_pool_csv_counts():
    cfg = _parse({"GROQ_API_KEYS": "gsk-valid-one,gsk-valid-two"})
    assert cfg.chains["auto"] == (GROQ_EP,)


def test_placeholder_secret_does_not_count():
    cfg = _parse({"GROQ_API_KEY": "changeme"})
    assert cfg.chains["auto"] == (GROQ_EP, OPENAI_EP, ANTHROPIC_EP)
    assert cfg.uncredentialed_chains == ("auto",)


def test_web_provider_always_credentialed():
    chains = {
        "auto": [
            {"provider": "web", "model": "gemini"},
            {"provider": "groq", "model": "openai/gpt-oss-20b"},
        ]
    }
    cfg = _parse({}, chains=chains)
    assert cfg.chains["auto"] == (Endpoint(provider="web", model="gemini"),)
    assert cfg.skipped_endpoints == (GROQ_EP,)
    assert cfg.uncredentialed_chains == ()


def test_numbered_suffix_key_counts():
    cfg = _parse({"OPENAI_API_KEY_2": "sk-numbered-enough"})
    assert cfg.chains["auto"] == (OPENAI_EP,)


def test_dedicated_monitor_key_excluded_from_pool():
    # *_MONITOR keys are reserved for maintenance jobs — adaptive_routing's
    # shared-pool doctrine excludes them from chat pools (parity check).
    assert provider_has_credentials("groq", {"GROQ_API_KEY_MONITOR": "gsk-monitor-enough"}) is False


def test_filtered_out_model_is_not_routable():
    cfg = _parse({"GROQ_API_KEY": "gsk-valid-enough-key"})
    assert cfg.chain_for("auto") == (GROQ_EP,)
    with pytest.raises(ConfigError):
        cfg.chain_for("gpt-4o-mini")


def test_provider_has_credentials_direct():
    assert provider_has_credentials("web", {}) is True
    assert provider_has_credentials("openai", {}) is False
    assert provider_has_credentials("openai", {"OPENAI_API_KEY": "short"}) is False
    assert provider_has_credentials("no-such-provider", {}) is False
    assert provider_has_credentials(
        "groq", {"SUPREMEAI_PROVIDER_KEY_GROQ": "bad,gsk-valid-enough"}
    ) is True
