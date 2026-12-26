#!/usr/bin/env python3
"""render_service_keys.py — Render কি-রেজলভ SSOT (#1506 A3, ফিক্স ইস্যু #1534)।

বাংলা: registry canonical → aliases; absent/malformed হলে None, অন্য account নয়।
শুধু local env/registry পড়ে; CLI key-value প্রকাশ করে না।
Usage: python scripts/ci/render_service_keys.py --role mcp --json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = REPO_ROOT / "config" / "service_registry.yaml"


def load_registry(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """service_registry.yaml পড়া; ব্যর্থ হলে খালি dict (fail-closed, ভুল fallback নয়)।"""
    try:
        import yaml  # বাংলা মন্তব্য: PyYAML অনুপস্থিত হলে import-time ব্যর্থতা এড়াতে লোকাল ইমপোর্ট
    except ImportError:
        print(
            "[render_service_keys] PyYAML অনুপস্থিত — রেজলভ fail-closed (None)",
            file=sys.stderr,
        )
        return {}
    target = path or REGISTRY_PATH
    try:
        with target.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        print(
            f"[render_service_keys] registry load failed ({type(exc).__name__}) — রেজলভ fail-closed (None)",
            file=sys.stderr,
        )
        return {}
    if not isinstance(data, dict):
        return {}
    services = data.get("services") or {}
    return services if isinstance(services, dict) else {}


_LEGACY_ROLE_ALIASES: dict[str, str] = {
    "api": "api_blue",
    "core": "api_green",
    "worker": "worker_blue",
    "scraper": "worker_green",
    "mcp": "mcp_blue",
    "mcp_backup": "mcp_green",
}


def resolve_api_key_env(
    env: dict[str, str],
    role: str | None,
    registry: dict[str, dict[str, Any]] | None = None,
) -> str | None:
    """রোলের প্রথম non-empty কি-env-নাম (canonical → aliases); না পেলে None।

    রিটার্ন মান env-ভ্যালু নয়, env-নাম — audit/classification টুলে উৎস-নাম দৃশ্যমান
    রাখতে (#1506 A3: কোন অ্যাকাউন্ট থেকে এল সেটা লগে থাকতে হবে)।
    """
    services = registry if registry is not None else load_registry()
    key = (role or "").strip().lower()
    svc = services.get(key) or services.get(_LEGACY_ROLE_ALIASES.get(key, ""))
    if not isinstance(svc, dict):
        return None
    canonical = svc.get("canonical_api_key_env")
    aliases = svc.get("api_key_aliases", [])
    # বাংলা: malformed alias-কে character-list বা coercion দিয়ে অন্য account key বানানো নয়।
    if canonical is not None and not isinstance(canonical, str):
        return None
    if not isinstance(aliases, list) or any(not isinstance(alias, str) for alias in aliases):
        return None
    names = ([canonical] if canonical else []) + aliases
    for name in names:
        if (env.get(name) or "").strip():
            return name
    return None


def resolve_api_key(
    env: dict[str, str],
    role: str | None,
    registry: dict[str, dict[str, Any]] | None = None,
) -> str | None:
    """রোলের আসল কি-ভ্যালু (canonical → aliases); না পেলে None — ভুল অ্যাকাউন্টে fallback নয়।"""
    name = resolve_api_key_env(env, role, registry)
    if name is None:
        return None
    return (env.get(name) or "").strip() or None


def main() -> int:
    ap = argparse.ArgumentParser(description="Render কি-রেজলভ SSOT (#1506 A3)")
    ap.add_argument("--role", help="registry রোল (mcp/core/worker/scraper/api/brain/ci-runner)")
    ap.add_argument("--all", action="store_true", help="সব রোলের রেজলভ ফলাফল")
    ap.add_argument("--json", action="store_true", help="JSON আউটপুট")
    args = ap.parse_args()

    env = {**_load_dotenv(), **os.environ}
    services = load_registry()

    if args.role:
        roles = [args.role]
    elif args.all:
        roles = sorted(services.keys())
    else:
        ap.error("--role অথবা --all দাও")
        return 2

    results: dict[str, Any] = {}
    for role in roles:
        env_name = resolve_api_key_env(env, role, services)
        resolved = resolve_api_key(env, role, services)
        results[role] = {
            "key_env": env_name,
            "resolved": bool(resolved),
        }
        if args.json:
            # কি-ভ্যালু কখনো প্রিন্ট হয় না — শুধু env-নাম ও রেজলভ-অবস্থা (নিরাপত্তা)
            continue
        state = f"{env_name} ✅" if env_name else "None (সৎ-স্কিপ)"
        print(f"{role:12s} → {state}")

    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0


def _load_dotenv() -> dict[str, str]:
    """রিপো-রুট .env পড়া (নিচু-প্রায়োরিটি; os.environ সবসময় জেত)।"""
    env: dict[str, str] = {}
    target = REPO_ROOT / ".env"
    if not target.is_file():
        return env
    try:
        with target.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError as exc:
        # বাংলা: env-only fallback দৃশ্যমান; exception message-এ credential থাকতে পারে।
        print(f"[render_service_keys] dotenv unavailable ({type(exc).__name__})", file=sys.stderr)
    return env


if __name__ == "__main__":
    sys.exit(main())
