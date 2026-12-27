#!/usr/bin/env python3
"""স্পেকের `servers` — এক জায়গায়, দুই ইঞ্জিনের জন্য (#2080 Phase 3)।

বাংলা: কেন দরকার
=================
`get_openapi()` কোনো `servers` লেখে না (FastAPI-তে ডিফল্ট `/`), ফলে committed
স্পেক দেখে বোঝা যায় না রুটগুলো **কোথায়** সার্ভ হয়। ZAP-এর `-O` কেবল *host
override* — spec নয়; তাই spec-এ `servers` না থাকলে স্ক্যানার আন্দাজে হোস্ট ধরে।

এখানে ঠিকানা আসে `config/service_registry.yaml` থেকে — হাতে লেখা নয়। রেজিস্ট্রি
বদলালে স্পেক রিজেনারেট করলেই ঠিকানা বদলায়, আর parity গার্ড (`--check`) পার্থক্য
ধরে ফেলে: **স্পেক আর কোড একই সত্য বলবে, ঠিকানাতেও**।

`servers` কে committed স্পেকে রেখেই parity তুলনা করা হয় — অর্থাৎ এই ফাংশন নিজেই
প্যারিটি-তুলনার অংশ, তাই ঠিকানা বদলে গেলে গেট লাল হবে, চুপচাপ নয়।
"""

from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
#: বাংলা: রেন্ডার হোস্টের একমাত্র SSOT — `ops/ci/sync_deployment_config.py` উৎপন্ন করে।
#: এখানে লিটারেল হোস্ট লেখা নিষিদ্ধ (`check_hardcoded_deployment_config.py` ধরবে),
#: কারণ তখন deployments বদলালে স্পেক পুরোনো ঠিকানা বলত — ঠিক যে চুপচাপ-অসত্য এই
#: ফাইলটা দূর করতে বানানো।
PUBLIC_ENDPOINTS = ROOT / "config/api-schemas/generated/public_endpoints.json"

#: বাংলা: সার্ভিস → `public_endpoints.json`-এর কী। হোস্ট এখানে লেখা হয় **না**।
_ENDPOINT_KEYS = {"gateway": "api_gateway", "core": "core"}  # বাংলা: manifest (public_endpoints.json) কী — sync_deployment_config-এর সাথে sync
#: বাংলা: শেষ অবলম্বন কেবল পোর্ট (হোস্ট নয়) — হোস্ট সর্বদা manifest থেকে।
_FALLBACK_PORTS = {"core": 8080, "gateway": 8787}


def _manifest_hosts() -> dict[str, str]:
    """বাংলা: `public_endpoints.json` → {service: direct_render_origin}."""
    try:
        data = json.loads(PUBLIC_ENDPOINTS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    endpoints = data.get("endpoints") or {}
    out: dict[str, str] = {}
    for service, key in _ENDPOINT_KEYS.items():
        origin = (endpoints.get(key) or {}).get("direct_render_origin")
        if isinstance(origin, str) and origin.startswith("http"):
            out[service] = origin.rstrip("/")
    return out


def _registry_targets() -> dict[str, tuple[str, int]]:
    """বাংলা: `config/service_registry.yaml` → {service: (production_url, container_port)}."""
    path = ROOT / "config/service_registry.yaml"
    try:
        import yaml  # noqa: PLC0415 (ঐচ্ছিক নির্ভরতা, ইচ্ছাকৃতভাবে দেরিতে)
    except ImportError:
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    services = data.get("services") or {}
    out: dict[str, tuple[str, int]] = {}
    for name, entry in services.items():
        if not isinstance(entry, dict):
            continue
        url = entry.get("production_url")
        port = entry.get("container_port") or entry.get("local_port")
        if isinstance(url, str) and url.startswith("http") and isinstance(port, int):
            out[name] = (url.rstrip("/"), port)
    return out


def servers_for(service: str) -> list[dict[str, str]]:
    """বাংলা: ওই সার্ভিসের জন্য OpenAPI `servers` এন্ট্রি (production, local)।

    হোস্টের ক্রম: deployment manifest (SSOT) → service registry (পোর্টসহ) → শুধু পোর্ট।
    লিটারেল হোস্ট কোথাও নেই, তাই ঠিকানা বদলালে কেবল manifest বদলায়।
    """
    url = _manifest_hosts().get(service, "")
    host, port = _registry_targets().get(service, ("", _FALLBACK_PORTS.get(service, 0)))
    url = url or host
    if not url:
        return []
    entries = [{"url": url, "description": "production (config/service_registry.yaml)"}]
    if port:
        entries.append({"url": f"http://localhost:{port}", "description": "local"})
    return entries


def with_servers(schema: dict, service: str) -> dict:
    """বাংলা: `servers` বসিয়ে স্পেক ফেরত — একই ইনপুটে একই আউটপুট (deterministic)।"""
    entries = servers_for(service)
    if entries:
        schema["servers"] = entries
    return schema


def target_url(schema: dict) -> str:
    """বাংলা: ZAP/স্ক্যানারের জন্য প্রথম ঠিকানা — `servers` না থাকলে খালি স্ট্রিং।"""
    servers = schema.get("servers") or []
    first = servers[0].get("url") if servers and isinstance(servers[0], dict) else ""
    return first or ""


if __name__ == "__main__":  # pragma: no cover - হাতে চালানোর সুবিধা
    import json
    import sys

    print(json.dumps({"core": servers_for("core"), "gateway": servers_for("gateway")},
                     indent=2, ensure_ascii=False))
    sys.exit(0 if os.environ.get("ALLOW_EMPTY") or servers_for("core") else 1)
