"""Phase 3 — Operational Config SSOT (timeouts, TTLs, schedules).

Consolidates scattered operational constants (timeouts, cache TTLs, schedule
intervals, retry budgets) into ONE validated, env-overridable SSOT. Mirrors
the control-plane ``system_configs`` / ``config_registry`` doctrine:
fail-closed (unknown key → default), zod-style validation, env override.

Categories:
  - timeouts:      per-operation timeouts (seconds)
  - ttl:           cache / session TTLs (seconds)
  - schedules:     cron-like interval overrides
  - retry:         retry budgets (attempts, backoff)

Edit ``operational_configs.json`` or set env vars (OPS_<KEY>) to change.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# ── Embedded defaults (SSOT seed) ───────────────────────────────────────────
DEFAULTS: dict[str, dict[str, Any]] = {
    "timeouts": {
        "http_request_s": 30,
        "llm_call_s": 60,
        "db_query_s": 15,
        "tool_invoke_s": 45,
        "scrape_s": 20,
    },
    "ttl": {
        "session_s": 3600,
        "cache_warm_s": 1800,
        "cache_cold_s": 86400,
        "rate_limit_window_s": 60,
        "feature_flag_cache_s": 300,
    },
    "schedules": {
        "heartbeat_min": 5,
        "cleanup_hour": 3,
        "sync_min": 15,
        "backup_hour": 2,
    },
    "retry": {
        "max_attempts": 3,
        "backoff_base_s": 1,
        "backoff_max_s": 30,
    },
}

_VALID_CATEGORIES = frozenset(DEFAULTS.keys())

_JSON_PATH = Path(__file__).resolve().parent / "operational_configs.json"


def load_json_dict(path: Path) -> dict[str, Any]:
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {k: v for k, v in data.items() if not k.startswith("_")}
        except (OSError, json.JSONDecodeError):
            logger.warning(
                "failed to load JSON config %s; falling back to empty defaults", path
            )
    return {}


def _load_json() -> dict[str, dict[str, Any]]:
    return load_json_dict(_JSON_PATH)


def _validate(cfg: dict[str, dict[str, Any]]) -> None:
    for cat, vals in cfg.items():
        if cat not in _VALID_CATEGORIES:
            raise ValueError(f"Unknown operational category: {cat!r}")
        if not isinstance(vals, dict):
            raise ValueError(f"Category {cat!r} must be a dict")
        for k, v in vals.items():
            if not isinstance(v, (int, float)) or v < 0:
                raise ValueError(f"Invalid value {v!r} for {cat}.{k}")


def _build() -> dict[str, dict[str, Any]]:
    merged = {c: dict(vals) for c, vals in DEFAULTS.items()}
    for cat, vals in _load_json().items():
        if cat not in merged:
            merged[cat] = {}
        merged[cat].update(vals)
    _validate(merged)
    return merged


_CACHE: dict[str, dict[str, Any]] | None = None


def _registry() -> dict[str, dict[str, Any]]:
    global _CACHE
    if _CACHE is None:
        _CACHE = _build()
    return _CACHE


def get_config(category: str, key: str | None = None) -> Any:
    """Resolve one value or a whole category. Env override: OPS_<UPPER_KEY>."""
    registry = _registry()
    if category not in registry:
        raise ValueError(f"Unknown operational category: {category!r}")
    if key is None:
        return dict(registry[category])
    if key not in registry[category]:
        raise ValueError(f"Unknown key {key!r} in {category!r}")
    env_val = os.environ.get(f"OPS_{key.upper()}")
    if env_val is not None:
        try:
            return type(registry[category][key])(env_val)
        except (ValueError, TypeError):
            return registry[category][key]
    return registry[category][key]


def get_timeout(name: str) -> int:
    return int(get_config("timeouts", name))


def get_ttl(name: str) -> int:
    return int(get_config("ttl", name))


def get_schedule(name: str) -> int:
    return int(get_config("schedules", name))


def get_retry(name: str) -> int:
    return int(get_config("retry", name))


def all_configs() -> dict[str, dict[str, Any]]:
    """বাংলা মন্তব্য: কার্যকর মান (env override সহ) — আগে কাঁচা registry ফেরত দিত, ফলে অ্যাডমিন
    Ops Config-এ সেভ করার পর রিলোডে পুরনো মান দেখাত, যদিও get_config() নতুন মান ব্যবহার করত।"""
    return {c: {k: get_config(c, k) for k in vals} for c, vals in _registry().items()}


def coerce_override(category: str, key: str, value: Any) -> int | float:
    """বাংলা মন্তব্য: অ্যাডমিন override-এর মান যাচাই করে key-এর নিজস্ব টাইপে রূপান্তর।

    bool বাদ (Python-এ True একটি int), ঋণাত্মক বাদ, আর int key-তে ভগ্নাংশ বাদ — আগে
    `2.5` env-এ বসত, get_config()-এর int("2.5") নীরবে ব্যর্থ হয়ে পুরনো মান ফিরত অথচ
    endpoint `updated: True` বলত। অজানা category/key → ValueError (get_config থেকে)।
    """
    current = get_config(category, key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError("Value must be a non-negative number")
    if isinstance(current, int) and not float(value).is_integer():
        raise ValueError(f"{category}.{key} must be a whole number")
    return type(current)(value)


def set_config_override(category: str, key: str, value: Any) -> Any:
    """বাংলা (Dynamic Audit crack 1b): admin override এখন operational_configs.json-এ
    persist হয় (atomic) — আগে শুধু কলিং প্রসেসের os.environ-এ লেখা হতো: রিস্টার্টে
    হারাত এবং core প্রসেস দেখতই না। JSON-এ লিখলে _build() merge করে, cache
    invalidate হলে পরের read-ই নতুন মান পায় (WARM)। ফেরত: কার্যকর মান।"""
    coerced = coerce_override(category, key, value)
    data = load_json_dict(_JSON_PATH)
    bucket = data.get(category)
    if not isinstance(bucket, dict):
        bucket = {}
        data[category] = bucket
    bucket[key] = coerced
    _JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(_JSON_PATH.parent), suffix=".tmp", prefix=".opcfg-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, _JSON_PATH)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    invalidate_cache()
    return get_config(category, key)


def invalidate_cache() -> None:
    global _CACHE
    _CACHE = None
