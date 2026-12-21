#!/usr/bin/env python3
"""Gateway-র OpenAPI স্পেক — `core/openapi.json`-এর সমকক্ষ, কিন্তু gateway অ্যাপের (#2080)।

বাংলা: কেন আলাদা ফাইল
======================
প্রতিটি অ্যাপ আলাদা রুট সার্ভ করে, আলাদা পোর্টে:

    core/main.py:app       → core/openapi.json    (core অ্যাপের রুট)
    gateway/main.py        → gateway/openapi.json (gateway অ্যাপের রুট)

প্রথমে সব একসাথে `core/openapi.json`-এ লেখা হতো, ফলে gateway-র রুটগুলো
(`/api/admin/trusted-browsers` ইত্যাদি) **ভুল স্পেকে** ছিল — আর core অ্যাপ
রিজেনারেট করলে সেগুলো নিঃশব্দে মুছে যেত। merged একটাই স্পেক বানানো হচ্ছে না,
কারণ তখন "কোন রুট কোন পোর্টে" তথ্যটাই হারায় — সেটা আরও খারাপ অসত্য।

Usage:
    python3 gateway/scripts/validate_gateway_openapi.py            # লেখে
    python3 gateway/scripts/validate_gateway_openapi.py --check    # লেখে না, কেবল তুলনা
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(ROOT / "ops" / "ci"))

SPEC = ROOT / "apps/gateway/openapi.json"
#: বাংলা: `--check` = কখনো লেখা নয় (core-এর `validate_openapi.py`-এর মতোই নীতি)।
CHECK_ONLY = "--check" in sys.argv[1:]
METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def build_schema() -> dict:
    """বাংলা: gateway অ্যাপ আগে তৈরি করি, তারপর `get_openapi()`।

    `create_app()` সব collaborator injectable রাখে (আইসাইন ডকুমেন্টে লেখা আছে),
    তাই খালি chains দিলেই অ্যাপ ওঠে — কোনো নেটওয়ার্ক বা API-কি লাগে না।
    """
    from fastapi.openapi.utils import get_openapi

    from gateway.config import GatewayConfig
    from gateway.main import create_app

    config = GatewayConfig(
        chains={},
        default_chain="auto",
        rate_limit_window_s=60,
        rate_limit_max_requests=10,
    )
    app = create_app(config)
    schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
    # বাংলা (#2080 Phase 3): ঠিকানা `config/service_registry.yaml` থেকে — `get_openapi()`
    # নিজে `servers` লেখে না, ফলে ZAP-এর মতো স্ক্যানার জানে না কোথায় আঘাত করতে হবে।
    sys.path.insert(0, str(ROOT / "scripts/ci"))
    from openapi_servers import with_servers  # noqa: PLC0415

    return with_servers(schema, "gateway")


def operations(schema: dict) -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for path, item in (schema.get("paths") or {}).items():
        for method, op in (item or {}).items():
            if method.lower() in METHODS and isinstance(op, dict):
                out[(path, method.upper())] = op.get("operationId")
    return out


def compare_with_committed(live: dict) -> int:
    """বাংলা: committed `gateway/openapi.json` বনাম এখনকার gateway অ্যাপ।"""
    if not SPEC.exists():
        print(f"[ERROR] {SPEC.relative_to(ROOT)} নেই — `--check` ছাড়া একবার চালান")
        return 1
    committed = json.loads(SPEC.read_text(encoding="utf-8"))
    live_ops, committed_ops = operations(live), operations(committed)
    missing = sorted(set(live_ops) - set(committed_ops))
    stale = sorted(set(committed_ops) - set(live_ops))
    renamed = [k for k in sorted(set(live_ops) & set(committed_ops)) if live_ops[k] != committed_ops[k]]

    print(f"committed spec : {len(committed_ops)} operations")
    print(f"live gateway   : {len(live_ops)} operations")
    for path, method in missing[:15]:
        print(f"  ❌ কোডে আছে, spec-এ নেই: {method:6} {path}")
    for path, method in stale[:15]:
        print(f"  ❌ spec-এ আছে, কোডে নেই: {method:6} {path}")
    for path, method in renamed[:10]:
        print(f"  ❌ operationId বদলেছে: {method} {path}")
    if missing or stale or renamed:
        print(f"❌ gateway openapi parity: {len(missing)} missing · {len(stale)} stale · {len(renamed)} renamed")
        return 1
    print("✅ gateway openapi parity: committed spec ও লাইভ gateway অ্যাপের প্রতিটি operation মেলে")
    return 0


def main() -> int:
    os.environ.setdefault("OPENAPI_GENERATION", "true")
    try:
        schema = build_schema()
    except Exception as exc:  # noqa: BLE001 - CLI boundary: এক সৎ বার্তা, ট্রেসব্যাক নয়
        print(f"[ERROR] gateway schema তৈরি হলো না: {exc}")
        return 1
    ops = operations(schema)
    if len(ops) < 50:
        print(f"[ERROR] মাত্র {len(ops)} operation — সন্দেহজনকভাবে কম, লেখা হবে না")
        return 1
    if CHECK_ONLY:
        return compare_with_committed(schema)
    SPEC.write_text(json.dumps(schema, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"✅ gateway spec লিখিত: {SPEC.relative_to(ROOT)} ({len(ops)} operations)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
