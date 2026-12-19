"""Regression tests for _ProviderKeyPool plural/comma-split discovery and ApiKeyVault google->GEMINI_API_KEY alias."""

from core.security.api_key_vault import ApiKeyVault
from core.llm.llm_gateway.registry import _MODEL_KEY_MAP, _ProviderKeyPool


def test_provider_key_pool_discovers_plural_api_keys_and_dedups(monkeypatch):
    for name in list(
        ("GROQ_API_KEYS", "GROQ_API_KEY", "GROQ_KEY", "GROQ")
        + tuple(f"GROQ_API_KEY_{i}" for i in range(1, 15))
        + tuple(f"GROQ_KEY_{i}" for i in range(1, 15))
        + tuple(f"GROQ_{i}" for i in range(1, 15))
    ):
        monkeypatch.delenv(name, raising=False)

    monkeypatch.setenv("GROQ_API_KEYS", "gsk_a, gsk_b")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_b")
    monkeypatch.setenv("GROQ_API_KEY_2", "gsk_c")

    keys = _ProviderKeyPool._keys_for(None, provider="groq")
    assert keys == ["gsk_a", "gsk_b", "gsk_c"]


def test_provider_key_pool_splits_comma_joined_base_and_numbered_env(monkeypatch):
    for name in list(
        ("GEMINI_API_KEYS", "GEMINI_API_KEY", "GEMINI_KEY", "GEMINI")
        + tuple(f"GEMINI_API_KEY_{i}" for i in range(1, 15))
        + tuple(f"GEMINI_KEY_{i}" for i in range(1, 15))
        + tuple(f"GEMINI_{i}" for i in range(1, 15))
    ):
        monkeypatch.delenv(name, raising=False)

    monkeypatch.setenv("GEMINI_API_KEY", "AIza_1, AIza_2")
    monkeypatch.setenv("GEMINI_API_KEY_2", "AIza_3,AIza_2")

    keys = _ProviderKeyPool._keys_for(None, provider="gemini")
    assert keys == ["AIza_1", "AIza_2", "AIza_3"]


def test_api_key_vault_google_falls_back_to_gemini_and_prefers_google(monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY_PRIMARY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-secret-1")

    vault = ApiKeyVault()
    monkeypatch.setattr(vault, "resolve_from_supabase_vault", lambda _p, _s="primary": None)

    resolved = vault.resolve("google")
    assert resolved.key == "gemini-secret-1"
    assert resolved.source == "env"

    monkeypatch.setenv("GOOGLE_API_KEY", "google-secret-override")
    vault2 = ApiKeyVault()
    monkeypatch.setattr(vault2, "resolve_from_supabase_vault", lambda _p, _s="primary": None)
    assert vault2.resolve("google").key == "google-secret-override"


def test_model_key_map_includes_infisical_providers_and_cohere_numbered_keys(monkeypatch):
    for name in ("cerebras", "cohere", "bai", "bynara", "routeme"):
        assert name in _MODEL_KEY_MAP

    for name in list(
        ("COHERE_API_KEYS", "COHERE_API_KEY", "COHERE_KEY", "COHERE")
        + tuple(f"COHERE_API_KEY_{i}" for i in range(1, 15))
    ):
        monkeypatch.delenv(name, raising=False)

    monkeypatch.setenv("COHERE_API_KEY_2", "cohere-2")
    monkeypatch.setenv("COHERE_API_KEY_3", "cohere-3")
    assert _ProviderKeyPool._keys_for(None, provider="cohere") == ["cohere-2", "cohere-3"]
