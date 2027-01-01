"""V.6 (2027-01-02): Groq free quota dropped to 100 RPD — de-weighted in
cascades and given a code-default free limit so quota-first scoring sinks it
as its daily budget burns. Env override (SUPREMEAI_FREE_LIMIT_GROQ) still wins.
"""

from service.pool import PROVIDER_DEFAULT_FREE_LIMITS, ProviderKeyPool
from service.route_arbiter import MODEL_PROVIDER_CASCADES


def test_groq_is_not_first_in_any_api_cascade():
    for model_id, cascade in MODEL_PROVIDER_CASCADES.items():
        if model_id == "supremeai-web":
            continue  # relay-only lane, no API providers
        assert cascade[0] != "groq", f"{model_id}: groq must not lead (V.6)"
        if "groq" in cascade:
            assert cascade.index("groq") >= 3, f"{model_id}: groq de-weighted to 4th+"


def test_code_default_free_limits_match_known_quotas():
    assert PROVIDER_DEFAULT_FREE_LIMITS["groq"] == 100
    assert PROVIDER_DEFAULT_FREE_LIMITS["openrouter"] == 50


def test_pool_uses_code_default_when_env_unset(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_FREE_LIMIT_GROQ", raising=False)
    monkeypatch.delenv("FREE_TIER_LIMIT_GROQ", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "sk-test-groq-key-1234567890")
    pool = ProviderKeyPool("groq", ["GROQ_API_KEY"])
    assert pool.slots, "fixture key must be discovered"
    assert pool.slots[0].free_limit == 100
    assert pool.slots[0].remaining_free == 100


def test_env_override_beats_code_default(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_FREE_LIMIT_GROQ", "14400")
    monkeypatch.setenv("GROQ_API_KEY", "sk-test-groq-key-1234567890")
    pool = ProviderKeyPool("groq", ["GROQ_API_KEY"])
    assert pool.slots[0].free_limit == 14400


def test_unknown_provider_stays_neutral(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_FREE_LIMIT_KILO", raising=False)
    monkeypatch.delenv("FREE_TIER_LIMIT_KILO", raising=False)
    monkeypatch.setenv("KILO_API_KEY", "sk-test-kilo-key-1234567890")
    pool = ProviderKeyPool("kilo", ["KILO_API_KEY"])
    assert pool.slots[0].free_limit is None
