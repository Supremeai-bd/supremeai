#!/usr/bin/env python3
"""Zero-Downtime 3+3 Blue-Green Rollout (Fire-and-Forget + Cloudflare Worker Cron).

বাংলা মন্তব্য: ৩টি মেইন + ৩টি ব্যাকআপ (৬টি আলাদা Render অ্যাকাউন্ট, প্রতি অ্যাকাউন্টে ১টি সার্ভিস):
  1. `config/service_registry.yaml` (SSOT) ও env var থেকে ৩টি জোড়ার URL ও হেলথ পাথ লোড করা।
  2. Cloudflare KV থেকে বর্তমান ACTIVE_*_BACKEND পড়া (inactive স্লট = Standby)।
  3. GitHub Actions-এ ০ মিনিট পোলিং: Standby-এ fire-and-forget Render ডিপ্লয় ট্রিগার করে
     Cloudflare KV-তে `PENDING_ROLLOUT_{kv_key}` (TTL 3600s) লেখা।
  4. Cloudflare Worker Cron (`*/2 * * * *`) ব্যাকগ্রাউন্ডে Standby-এর হেলথ 200 OK যাচাই করে
     KV সুইচ করবে এবং পুরোনো Active-এ সিঙ্ক-ডিপ্লয় ট্রিগার করবে ($0 GitHub minutes)।
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

RENDER_API_BASE = "https://api.render.com/v1"
CF_API_BASE = "https://api.cloudflare.com/client/v4"
PENDING_ROLLOUT_TTL_SECONDS = 3600
REGISTRY_PATH = Path(__file__).resolve().parents[2] / "config" / "service_registry.yaml"


@dataclass(frozen=True)
class BackendSlot:
    name: str
    url: str
    health_path: str
    service_id_env: str
    api_key_env: str


def _load_registry_services() -> dict[str, dict]:
    try:
        import yaml
    except ImportError:
        return {}
    if not REGISTRY_PATH.exists():
        return {}
    data = yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8")) or {}
    return data.get("services") or {}


def _slot_from_registry(
    services: dict[str, dict],
    key: str,
    *,
    default_name: str,
    default_health: str,
    url_env: str,
    service_id_env: str,
    api_key_env: str,
    health_path_override: str | None = None,
) -> BackendSlot:
    entry = services.get(key) or {}
    url = (os.environ.get(url_env) or entry.get("production_url") or "").strip().rstrip("/")
    health_path = health_path_override or str(
        entry.get("liveness_path") or entry.get("health_path") or default_health
    )
    return BackendSlot(
        name=str(entry.get("render_name") or default_name),
        url=url,
        health_path=health_path,
        service_id_env=service_id_env,
        api_key_env=api_key_env,
    )


def build_pairs(
    services: dict[str, dict] | None = None,
) -> tuple[tuple[str, BackendSlot, BackendSlot], ...]:
    """Build the 3 Blue-Green backend pairs from `config/service_registry.yaml` + env vars."""
    svcs = _load_registry_services() if services is None else services
    return (
        (
            "ACTIVE_API_BACKEND",
            _slot_from_registry(
                svcs,
                "api",
                default_name="supremeai-api",
                default_health="/healthz",
                url_env="RENDER_API_URL",
                service_id_env="RENDER_API_SERVICE_ID",
                api_key_env="RENDER_API_KEY_5",
            ),
            _slot_from_registry(
                svcs,
                "core",
                default_name="supremeai-primary",
                default_health="/healthz",
                url_env="RENDER_PRIMARY_URL",
                service_id_env="RENDER_CORE_SERVICE_ID",
                api_key_env="RENDER_API_KEY_1",
                health_path_override="/healthz",
            ),
        ),
        (
            "ACTIVE_WORKER_BACKEND",
            _slot_from_registry(
                svcs,
                "worker",
                default_name="supremeai-worker",
                default_health="/health",
                url_env="RENDER_WORKER_URL",
                service_id_env="RENDER_WORKER_SERVICE_ID",
                api_key_env="RENDER_API_KEY_2",
            ),
            _slot_from_registry(
                svcs,
                "scraper",
                default_name="supremeai-browser",
                default_health="/health",
                url_env="RENDER_SCRAPER_URL",
                service_id_env="RENDER_SCRAPER_SERVICE_ID",
                api_key_env="RENDER_API_KEY_3",
            ),
        ),
        (
            "ACTIVE_MCP_BACKEND",
            _slot_from_registry(
                svcs,
                "mcp",
                default_name="supremeai-mcp-tower-live",
                default_health="/health",
                url_env="RENDER_MCP_URL",
                service_id_env="RENDER_MCP_SERVICE_ID",
                api_key_env="RENDER_API_KEY_PAYKARI",
            ),
            BackendSlot(
                name="supremeai-mcp-backup",
                url=os.environ.get("RENDER_MCP_BACKUP_URL", "").strip().rstrip("/"),
                health_path="/health",
                service_id_env="RENDER_MCP_BACKUP_SERVICE_ID",
                api_key_env="RENDER_API_KEY_4",
            ),
        ),
    )


def select_standby_and_active(
    current_active_url: str | None, slot_a: BackendSlot, slot_b: BackendSlot
) -> tuple[BackendSlot, BackendSlot]:
    """Return (standby_slot, old_active_slot) based on current KV value."""
    normalized = (current_active_url or "").strip().rstrip("/")
    if slot_b.url and normalized == slot_b.url.rstrip("/"):
        return slot_a, slot_b
    return slot_b, slot_a


def build_pending_rollout_payload(
    kv_key: str,
    standby: BackendSlot,
    old_active: BackendSlot,
    deploy_id: str | None,
    target_sha: str,
    old_active_service_id: str,
) -> dict[str, str | None]:
    """Build the JSON payload consumed by the Cloudflare Worker Cron."""
    return {
        "kv_key": kv_key,
        "standby_name": standby.name,
        "standby_url": standby.url,
        "standby_health": standby.health_path,
        "old_active_url": old_active.url,
        "old_active_service_id": old_active_service_id,
        "old_active_key_env": old_active.api_key_env,
        "deploy_id": deploy_id,
        "target_sha": target_sha,
    }


def _kv_url(account_id: str, namespace_id: str, key: str, ttl: int | None = None) -> str:
    base = f"{CF_API_BASE}/accounts/{account_id}/storage/kv/namespaces/{namespace_id}/values/{key}"
    return f"{base}?expiration_ttl={ttl}" if ttl else base


def read_kv_value(account_id: str, namespace_id: str, token: str, key: str) -> str | None:
    req = urllib.request.Request(
        _kv_url(account_id, namespace_id, key),
        method="GET",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode("utf-8").strip()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        print(f"WARN: KV read failed for {key} (HTTP {exc.code})")
        return None
    except Exception as exc:
        print(f"WARN: KV read error for {key}: {exc}")
        return None


def write_kv_value(
    account_id: str,
    namespace_id: str,
    token: str,
    key: str,
    value: str,
    *,
    ttl: int | None = None,
) -> bool:
    req = urllib.request.Request(
        _kv_url(account_id, namespace_id, key, ttl=ttl),
        data=value.encode("utf-8"),
        method="PUT",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "text/plain"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(f"KV PUT {key} (CF KV HTTP {resp.status})")
            return 200 <= resp.status < 300
    except Exception as exc:
        print(f"WARN: KV write failed for {key}: {exc}")
        return False


def trigger_render_deploy(service_id: str, api_key: str) -> str | None:
    req = urllib.request.Request(
        f"{RENDER_API_BASE}/services/{service_id}/deploys",
        data=json.dumps({"clearCache": "do_not_clear"}).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8") or "{}")
            return payload.get("id")
    except Exception as exc:
        print(f"WARN: Render deploy trigger failed for {service_id}: {exc}")
        return None


def _slot_creds(slot: BackendSlot) -> tuple[str, str]:
    return (
        os.environ.get(slot.service_id_env, "").strip(),
        os.environ.get(slot.api_key_env, "").strip(),
    )


def run_rollout() -> int:
    cf_token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    cf_acc = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    cf_ns = os.environ.get("CLOUDFLARE_KV_NAMESPACE_ID", "").strip()
    if not (cf_token and cf_acc and cf_ns):
        print("Cloudflare KV credentials not configured; skipping Blue-Green rollout.")
        return 0

    target_sha = os.environ.get("GITHUB_SHA", "").strip()

    for kv_key, slot_a, slot_b in build_pairs():
        if not slot_a.url:
            print(f"WARN: [{kv_key}] Primary URL missing; skipping.")
            continue
        if not slot_b.url:
            write_kv_value(cf_acc, cf_ns, cf_token, kv_key, slot_a.url)
            continue

        current = read_kv_value(cf_acc, cf_ns, cf_token, kv_key)
        standby, old_active = select_standby_and_active(current, slot_a, slot_b)
        print(f"[{kv_key}] active={old_active.name} -> standby={standby.name} (fire-and-forget)")

        sb_id, sb_key = _slot_creds(standby)
        deploy_id = trigger_render_deploy(sb_id, sb_key) if (sb_id and sb_key) else None
        old_id, _ = _slot_creds(old_active)

        pending_key = f"PENDING_ROLLOUT_{kv_key}"
        payload = build_pending_rollout_payload(
            kv_key=kv_key,
            standby=standby,
            old_active=old_active,
            deploy_id=deploy_id,
            target_sha=target_sha,
            old_active_service_id=old_id,
        )
        write_kv_value(
            cf_acc,
            cf_ns,
            cf_token,
            pending_key,
            json.dumps(payload),
            ttl=PENDING_ROLLOUT_TTL_SECONDS,
        )
    return 0


def self_test() -> int:
    pairs = build_pairs()
    assert len(pairs) == 3, f"Expected 3 Blue-Green pairs, got {len(pairs)}"
    slot_a = BackendSlot("slot-a", "https://slot-a.example.invalid", "/health", "ID_A", "KEY_A")
    slot_b = BackendSlot("slot-b", "https://slot-b.example.invalid", "/health", "ID_B", "KEY_B")
    sb, act = select_standby_and_active(None, slot_a, slot_b)
    assert sb == slot_b and act == slot_a
    sb, act = select_standby_and_active(slot_a.url, slot_a, slot_b)
    assert sb == slot_b and act == slot_a
    sb, act = select_standby_and_active(slot_b.url + "/", slot_a, slot_b)
    assert sb == slot_a and act == slot_b
    payload = build_pending_rollout_payload(
        "ACTIVE_API_BACKEND", sb, act, "dep-123", "abc123", "srv-old"
    )
    assert payload["standby_url"] == slot_a.url
    assert payload["old_active_service_id"] == "srv-old"
    assert payload["old_active_key_env"] == "KEY_B"
    api_keys = {slot.api_key_env for _, a, b in pairs for slot in (a, b)}
    assert len(api_keys) == 6, f"Expected 6 distinct Render API keys, got {len(api_keys)}"
    print("blue_green_rollout self-test: PASS (3 pairs, 6 distinct workspaces, fire-and-forget)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="3+3 Zero-Downtime Blue-Green Rollout")
    parser.add_argument("--self-test", action="store_true", help="Run hermetic unit checks")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    return run_rollout()


if __name__ == "__main__":
    sys.exit(main())
