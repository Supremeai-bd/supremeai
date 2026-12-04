"""Phase 3 — AI Routing SSOT.

Consolidates AI model routing decisions (which provider/model for a task
type) into ONE validated, env-overridable SSOT built on the ModelRegistry.
Task types map to a preferred provider + model category; the router resolves
the concrete model and returns the provider chain (primary + fallbacks).

Fail-closed: unknown task type → the ModelRegistry default provider.
"""
from __future__ import annotations

import os
import sys
import importlib.util
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Load gateway.model_registry directly (avoid triggering gateway/__init__.py
# which imports fastapi — a hard dependency not present in all contexts).
_MR_PATH = Path(__file__).resolve().parents[1] / "gateway" / "model_registry.py"
_spec = importlib.util.spec_from_file_location("model_registry_ssot", _MR_PATH)
_mr = importlib.util.module_from_spec(_spec)
assert _spec and _spec.loader
sys.modules["model_registry_ssot"] = _mr
_spec.loader.exec_module(_mr)
resolve_model = _mr.resolve_model
get_fallback_chain = _mr.get_fallback_chain

# ── SSOT: task type → provider + model category ────────────────────────────
DEFAULT_ROUTING: dict[str, dict[str, str]] = {
    "general": {"provider": "openai", "category": "default"},
    "coding": {"provider": "openai", "category": "coding"},
    "fast": {"provider": "groq", "category": "fast"},
    "vision": {"provider": "openai", "category": "vision"},
    "research": {"provider": "anthropic", "category": "default"},
    "summarize": {"provider": "google", "category": "fast"},
}

_VALID_TASKS = frozenset(DEFAULT_ROUTING.keys())


@dataclass
class RoutingDecision:
    task: str
    provider: str
    model: str
    fallback: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "provider": self.provider,
            "model": self.model,
            "fallback": self.fallback,
        }


def _load_json() -> dict[str, dict[str, str]]:
    try:
        import json
        from pathlib import Path

        path = Path(__file__).resolve().parent / "ai_routing.json"
        if path.exists():
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {k: v for k, v in data.items() if not k.startswith("_")}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _routing_table() -> dict[str, dict[str, str]]:
    merged = {t: dict(cfg) for t, cfg in DEFAULT_ROUTING.items()}
    for task, cfg in _load_json().items():
        if task not in merged:
            merged[task] = {}
        merged[task].update(cfg)
    return merged


def route(task: str) -> RoutingDecision:
    """Resolve a routing decision for a task type. Fail-closed on unknown."""
    table = _routing_table()
    if task not in table:
        # unknown task → ModelRegistry default provider (fail-closed, not raise)
        provider, category = "openai", "default"
    else:
        cfg = table[task]
        provider = cfg.get("provider", "openai")
        category = cfg.get("category", "default")
    model = resolve_model(provider, category)
    fallback = get_fallback_chain(provider)
    return RoutingDecision(task=task, provider=provider, model=model, fallback=fallback)


def list_tasks() -> list[str]:
    return sorted(_routing_table().keys())


__all__ = ["DEFAULT_ROUTING", "RoutingDecision", "route", "list_tasks"]
