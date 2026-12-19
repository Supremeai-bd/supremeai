"""Phase 3 — Dynamic API Key Vault (api_key_vault).

A dynamic, admin-driven vault for provider API keys. Centralizes provider
secret access behind one SSOT so keys are never hardcoded in code. Resolution:
Supabase Vault (service-role RPC ``vault_get_api_key``) → env vars; runtime
rotation overrides both. Never logged, never
exposed in responses. Fail-closed: missing key → lookup fails, caller must
fall back to the sovereign/free path.

Keys are addressed by provider + slot (e.g. openai/primary). The vault
resolves the active key for a slot and supports rotation (mark a new key
active without dropping the old one until it drains).
"""

from __future__ import annotations

import os
import re
import time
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


# বাংলা: vault secret-এর নাম `<provider>_<slot>_api_key` — RPC-র regex guard-এর সাথে হুবহু মেলে
# (core/database/migrations/20261207_vault_get_api_key_rpc.sql)।
_SECRET_NAME_RE = re.compile(r"^[a-z0-9]+(_[a-z0-9]+)*_api_key$")
VAULT_MISS_TTL_SECONDS = 60.0


@dataclass
class VaultKey:
    provider: str
    slot: str
    key: str
    source: str  # "supabase_vault" | "env" | "rotated" | "missing"


_PROVIDER_ENV_ALIASES: dict[str, tuple[str, ...]] = {
    "google": ("GEMINI",),
}


class ApiKeyVault:
    """Dynamic API key vault — resolve, rotate, status. Never logs key material."""

    def __init__(self) -> None:
        # slot → (active key, source) — source cache-hit-এও সঠিক থাকে (#1745 সবসময় "env" বলত)
        self._active: dict[tuple[str, str], tuple[str, str]] = {}
        # vault miss negative cache: (provider, slot) → monotonic expiry
        self._vault_miss_until: dict[tuple[str, str], float] = {}

    @staticmethod
    def secret_name(provider: str, slot: str = "primary") -> str:
        return f"{provider}_{slot}_api_key".lower()

    def resolve_from_supabase_vault(self, provider: str, slot: str = "primary") -> str | None:
        """Resolve a key from Supabase Vault via the service-role-only RPC ``vault_get_api_key``.

        বাংলা: PostgREST `vault` schema expose করে না, তাই সরাসরি
        `table("decrypted_secrets")` কখনো কাজ করে না — RPC-ই একমাত্র পথ। backend নেই /
        RPC নেই / secret নেই → None (env fallback), আর miss VAULT_MISS_TTL_SECONDS (60s)
        cache হয় যাতে status() প্রতিবার network-এ না যায়। কখনো key log হয় না।
        """
        cache_key = (provider, slot)
        if self._vault_miss_until.get(cache_key, 0.0) > time.monotonic():
            return None
        name = self.secret_name(provider, slot)
        value: str | None = None
        if _SECRET_NAME_RE.match(name):
            try:
                from core.database.control_plane_client import control_plane_handle

                resp = control_plane_handle().rpc("vault_get_api_key", {"p_name": name}).execute()
                data = getattr(resp, "data", None)
                if isinstance(data, str) and data:
                    value = data
            except Exception as exc:
                logger.debug(f"[api-key-vault] supabase_vault lookup skipped: {type(exc).__name__}")
        if value is None:
            self._vault_miss_until[cache_key] = time.monotonic() + VAULT_MISS_TTL_SECONDS
        return value

    def _env_key(self, provider: str, slot: str) -> str | None:
        # OPENAI_API_KEY or OPENAI_API_KEY_PRIMARY; google also falls back to GEMINI_API_KEY
        prov_u = provider.upper()
        slot_u = slot.upper()
        candidates = [
            f"{prov_u}_API_KEY",
            f"{prov_u}_API_KEY_{slot_u}",
        ]
        for alias in _PROVIDER_ENV_ALIASES.get(provider.lower(), ()):
            candidates.extend([f"{alias}_API_KEY", f"{alias}_API_KEY_{slot_u}"])
        for name in candidates:
            val = os.getenv(name)
            if val:
                return val
        return None

    def resolve(self, provider: str, slot: str = "primary") -> VaultKey:
        """Resolve the active key for (provider, slot). Fail-closed on missing."""
        cache_key = (provider, slot)
        if cache_key in self._active:
            key, source = self._active[cache_key]
            return VaultKey(provider, slot, key, source)
        vault_val = self.resolve_from_supabase_vault(provider, slot)
        if vault_val:
            self._active[cache_key] = (vault_val, "supabase_vault")
            return VaultKey(provider, slot, vault_val, "supabase_vault")
        env_val = self._env_key(provider, slot)
        if env_val:
            self._active[cache_key] = (env_val, "env")
            return VaultKey(provider, slot, env_val, "env")
        return VaultKey(provider, slot, "", "missing")

    def rotate(self, provider: str, slot: str, new_key: str) -> dict[str, Any]:
        """Rotate the active key for a slot. Fail-closed: unknown provider."""
        if provider not in PROVIDER_SLOTS:
            raise ValueError(f"Unknown vault provider: {provider!r}")
        if not new_key:
            raise ValueError("Rotation key must be non-empty")
        self._active[(provider, slot)] = (new_key, "rotated")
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
