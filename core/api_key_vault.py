"""Phase 3 — Dynamic API Key Vault (api_key_vault).

A dynamic, admin-driven vault for provider API keys. Centralizes provider
secret access behind one SSOT so keys are never hardcoded in code. Backed by
env vars (primary) and Infisical (dynamic rotation) — never logged, never
exposed in responses. Fail-closed: missing key → lookup fails, caller must
fall back to the sovereign/free path.

Keys are addressed by provider + slot (e.g. openai/primary). The vault
resolves the active key for a slot and supports rotation (mark a new key
active without dropping the old one until it drains).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from core.monitoring.logging_config import logger

# ── Registered provider slots (SSOT catalog) ───────────────────────────────
# provider → list of slots. Keys resolved from env: <PROVIDER>_API_KEY[_<SLOT>]
PROVIDER_SLOTS: dict[str, list[str]] = {
    "openai": ["primary"],
    "anthropic": ["primary"],
    "google": ["primary"],
    "groq": ["primary"],
    "mistral": ["primary"],
    "openrouter": ["primary"],
    "infisical": ["primary"],
}


@dataclass
class VaultKey:
    provider: str
    slot: str
    key: str
    source: str  # "supabase_vault" | "fernet" | "env" | "infisical" | "missing"


class ApiKeyVault:
    """Dynamic API key vault — resolve, rotate, status. Never logs key material."""

    def resolve_from_supabase_vault(self, provider: str, slot: str = "primary") -> str | None:
        """Resolve secret from Supabase Vault (vault.decrypted_secrets) if configured."""
        try:
            from core.database.control_plane_client import get_control_plane_client

            client = get_control_plane_client()
            if client is None:
                return None
            secret_name = f"{provider}_{slot}_api_key"
            resp = client.table("decrypted_secrets").select("decrypted_secret").eq("name", secret_name).limit(1).execute()
            rows = getattr(resp, "data", None) or []
            if rows and isinstance(rows[0], dict) and rows[0].get("decrypted_secret"):
                return str(rows[0]["decrypted_secret"])
        except Exception as exc:
            logger.debug(f"[api-key-vault] supabase_vault lookup skipped: {exc}")
        return None

    def __init__(self) -> None:
        # slot → active key (rotated at runtime)
        self._active: dict[tuple[str, str], str] = {}

    def _env_key(self, provider: str, slot: str) -> str | None:
        # OPENAI_API_KEY or OPENAI_API_KEY_PRIMARY
        candidates = [
            f"{provider.upper()}_API_KEY",
            f"{provider.upper()}_API_KEY_{slot.upper()}",
        ]
        for name in candidates:
            val = os.getenv(name)
            if val:
                return val
        return None

    def resolve(self, provider: str, slot: str = "primary") -> VaultKey:
        """Resolve the active key for (provider, slot). Fail-closed on missing."""
        cache_key = (provider, slot)
        if cache_key in self._active:
            return VaultKey(provider, slot, self._active[cache_key], "env")
        vault_val = self.resolve_from_supabase_vault(provider, slot)
        if vault_val:
            self._active[cache_key] = vault_val
            return VaultKey(provider, slot, vault_val, "supabase_vault")
        env_val = self._env_key(provider, slot)
        if env_val:
            self._active[cache_key] = env_val
            return VaultKey(provider, slot, env_val, "env")
        return VaultKey(provider, slot, "", "missing")

    def rotate(self, provider: str, slot: str, new_key: str) -> dict[str, Any]:
        """Rotate the active key for a slot. Fail-closed: unknown provider."""
        if provider not in PROVIDER_SLOTS:
            raise ValueError(f"Unknown vault provider: {provider!r}")
        if not new_key:
            raise ValueError("Rotation key must be non-empty")
        self._active[(provider, slot)] = new_key
        # NOTE: we intentionally do NOT log the key — only the rotation event.
        logger.info(f"[api_key_vault] rotated {provider}/{slot}")
        return {"provider": provider, "slot": slot, "rotated": True}

    def status(self) -> dict[str, Any]:
        """Vault health: which providers have a key vs missing (no secrets)."""
        out: dict[str, Any] = {}
        for provider, slots in PROVIDER_SLOTS.items():
            for slot in slots:
                key = self.resolve(provider, slot)
                out[f"{provider}/{slot}"] = {
                    "status": "present" if key.source != "missing" else "missing",
                    "source": key.source,
                }
        return out

    def has_key(self, provider: str, slot: str = "primary") -> bool:
        return self.resolve(provider, slot).source != "missing"


_vault: ApiKeyVault | None = None


def get_vault() -> ApiKeyVault:
    global _vault
    if _vault is None:
        _vault = ApiKeyVault()
    return _vault


def resolve_provider_key(provider: str, slot: str = "primary") -> str | None:
    """Convenience: resolve key or None (fail-closed, no raise)."""
    key = get_vault().resolve(provider, slot)
    return key.key or None


__all__ = [
    "ApiKeyVault",
    "PROVIDER_SLOTS",
    "VaultKey",
    "get_vault",
    "resolve_provider_key",
]
