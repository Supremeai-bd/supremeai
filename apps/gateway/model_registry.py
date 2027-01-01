"""Model Registry — Single Source of Truth for model IDs (Phase 2 SSOT).

Consolidates hardcoded model strings scattered across gateway/core/scripts
into one validated registry. Fail-closed: unknown models are rejected,
unknown providers are rejected. Edit ``model_registry.json`` (or the embedded
defaults) to change model selection — no code changes.

Categories:
  - general:    default general-purpose models
  - coding:     coding/refactor models
  - fast:       low-latency / cheap models
  - vision:     multimodal models
  - fallback:   provider fallback chains
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# ── Embedded defaults (SSOT seed — mirrors model_registry.json) ───────────────
DEFAULT_REGISTRY: dict[str, dict[str, Any]] = {
    "openai": {
        "default": "gpt-4o-mini",
        "fast": "gpt-4o-mini",
        "coding": "gpt-4o",
        "vision": "gpt-4o",
        "fallback": ["gpt-4o-mini", "gpt-4o", "gpt-3.5-turbo"],
    },
    "anthropic": {
        "default": "claude-3-5-sonnet-20241022",
        "fast": "claude-3-haiku",
        "coding": "claude-3-5-sonnet-20241022",
        "vision": "claude-3-5-sonnet-20241022",
        "fallback": ["claude-3-5-sonnet-20241022", "claude-3-haiku"],
    },
    "google": {
        "default": "gemini-flash-lite-latest",
        "fast": "gemini-flash-lite-latest",
        "coding": "gemini-2.5-pro",
        "vision": "gemini-2.5-pro",
        "fallback": ["gemini-flash-lite-latest", "gemini-2.5-pro"],
    },
    "groq": {
        "default": "openai/gpt-oss-20b",
        "fast": "openai/gpt-oss-20b",
        "coding": "openai/gpt-oss-120b",
        "vision": "openai/gpt-oss-120b",
        "fallback": ["openai/gpt-oss-20b", "openai/gpt-oss-120b"],
    },
    "mistral": {
        "default": "mixtral-8x7b",
        "fast": "mixtral-8x7b",
        "coding": "mixtral-8x7b",
        "vision": "mixtral-8x7b",
        "fallback": ["mixtral-8x7b"],
    },
}

KNOWN_PROVIDERS = frozenset(DEFAULT_REGISTRY.keys())
KNOWN_CATEGORIES = frozenset({"default", "fast", "coding", "vision", "fallback"})


@dataclass
class ModelEntry:
    provider: str
    category: str
    model: str
    is_list: bool = False  # fallback chains are lists


def _load_json_override() -> dict[str, dict[str, Any]]:
    """Load model_registry.json if present (env override or repo file)."""
    candidates = [
        os.environ.get("MODEL_REGISTRY_PATH"),
        str(Path(__file__).resolve().parent / "model_registry.json"),
    ]
    for path in candidates:
        if path and Path(path).exists():
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    # skip metadata keys (e.g. "_comment")
                    return {k: v for k, v in data.items() if not k.startswith("_")}
            except (OSError, json.JSONDecodeError):
                continue
    return {}


def _validate(registry: dict[str, dict[str, Any]]) -> None:
    """Fail-closed validation: unknown provider/category rejected."""
    for provider, cats in registry.items():
        if provider not in KNOWN_PROVIDERS:
            raise ValueError(f"Unknown provider in model registry: {provider!r}")
        if not isinstance(cats, dict):
            raise ValueError(f"Provider {provider!r} must map to a dict of categories")
        for cat, val in cats.items():
            if cat not in KNOWN_CATEGORIES:
                raise ValueError(f"Unknown category {cat!r} for provider {provider!r}")
            if cat == "fallback":
                if not isinstance(val, list) or not val:
                    raise ValueError(f"fallback for {provider!r} must be a non-empty list")
            elif not isinstance(val, str) or not val:
                raise ValueError(f"{cat} for {provider!r} must be a non-empty string")


def build_registry() -> dict[str, dict[str, Any]]:
    """Build the validated registry: JSON override merged over defaults."""
    override = _load_json_override()
    merged = {p: dict(cats) for p, cats in DEFAULT_REGISTRY.items()}
    for provider, cats in override.items():
        if provider not in merged:
            merged[provider] = {}
        merged[provider].update(cats)
    _validate(merged)
    return merged


_REGISTRY: dict[str, dict[str, Any]] | None = None


def get_registry() -> dict[str, dict[str, Any]]:
    """Return the cached validated registry (built once, fail-closed)."""
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = build_registry()
    return _REGISTRY


def resolve_model(provider: str, category: str = "default") -> str:
    """Resolve a model ID for (provider, category). Fail-closed on unknown."""
    registry = get_registry()
    if provider not in registry:
        raise ValueError(f"Unknown provider: {provider!r}")
    cats = registry[provider]
    if category == "fallback":
        chain = cats.get("fallback", [])
        if not chain:
            raise ValueError(f"No fallback chain for {provider!r}")
        return chain[0]
    val = cats.get(category)
    if val is None:
        # fall through to default
        val = cats.get("default")
    if not val:
        raise ValueError(f"No model for provider={provider!r} category={category!r}")
    return val


def resolve_model_from_env(env_key: str, provider: str, category: str = "default") -> str:
    """Resolve model: env override (e.g. OPENAI_MODEL) → registry → fail-closed."""
    env_val = os.environ.get(env_key)
    if env_val:
        return env_val
    return resolve_model(provider, category)


def get_fallback_chain(provider: str) -> list[str]:
    """Return the ordered fallback chain for a provider."""
    registry = get_registry()
    if provider not in registry:
        raise ValueError(f"Unknown provider: {provider!r}")
    return list(registry[provider].get("fallback", []))


def list_models(provider: str | None = None) -> list[ModelEntry]:
    """List all registered models (optionally filtered by provider)."""
    registry = get_registry()
    out: list[ModelEntry] = []
    providers = [provider] if provider else list(registry.keys())
    for prov in providers:
        if prov not in registry:
            continue
        for cat, val in registry[prov].items():
            if cat == "fallback":
                for m in val:
                    out.append(ModelEntry(prov, cat, m, is_list=True))
            else:
                out.append(ModelEntry(prov, cat, val))
    return out


def invalidate_registry() -> None:
    """Reset the cache (for tests / hot reload)."""
    global _REGISTRY
    _REGISTRY = None
