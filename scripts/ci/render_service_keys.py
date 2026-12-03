#!/usr/bin/env python3
"""Registry-driven Render service API-key resolution (#1506 A3).

`config/service_registry.yaml` = SSOT: প্রতিটি service-এর `canonical_api_key_env`
+ `api_key_aliases`। এই মডিউল render-service-name → registry logical name →
canonical → aliases ক্রমে প্রথম non-empty env-ভ্যালু বহন করা env-নাম/মান দেয়।

কোনোটাই না পেলে `None` — **ভুল account-এ fallback নয়** (#1506 A3: mcp-কে
RENDER_API_KEY_4 দিয়ে হিসাব করা ভুল অ্যাকাউন্ট ছিল)।
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

REGISTRY_PATH = Path(__file__).resolve().parents[2] / "config" / "service_registry.yaml"

# Render service name (deploy identity) → registry logical key.
# একমাত্র coupling-বিন্দু; নতুন service হলে এখানে + registry-তে যোগ করতে হবে।
RENDER_SERVICE_TO_REGISTRY: dict[str, str] = {
    "supremeai-api": "api",
    "supremeai-worker-node": "worker",
    "supremeai-scraper-node": "scraper",
    "supremeai-mcp-tower": "mcp",
    "supremeai-primary-node": "core",
    "supremeai-brain": "brain",
    # registry logical names direct:
    "api": "api",
    "worker": "worker",
    "scraper": "scraper",
    "mcp": "mcp",
    "core": "core",
    "brain": "brain",
    "ci-runner": "ci-runner",
}


def load_registry(registry_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(registry_path) if registry_path else REGISTRY_PATH
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data.get("services") or {}


def _candidate_env_names(service: str, registry: dict[str, Any]) -> list[str]:
    logical = RENDER_SERVICE_TO_REGISTRY.get(service, service)
    spec = registry.get(logical) or {}
    names: list[str] = []
    if spec.get("canonical_api_key_env"):
        names.append(spec["canonical_api_key_env"])
    names.extend(spec.get("api_key_aliases") or [])
    return names


def resolve_api_key_env(
    service: str, env: dict[str, str] | None = None, registry_path: str | Path | None = None
) -> str | None:
    """প্রথম non-empty ভ্যালু বহন করা env-var-এর **নাম**; কোনোটা না থাকলে None।"""
    environment = env if env is not None else os.environ
    for env_name in _candidate_env_names(service, load_registry(registry_path)):
        if (environment.get(env_name) or "").strip():
            return env_name
    return None


def resolve_api_key(
    service: str, env: dict[str, str] | None = None, registry_path: str | Path | None = None
) -> str | None:
    """প্রথম non-empty API-key **মান**; কোনোটা না থাকলে None।"""
    environment = env if env is not None else os.environ
    for env_name in _candidate_env_names(service, load_registry(registry_path)):
        value = (environment.get(env_name) or "").strip()
        if value:
            return value
    return None
