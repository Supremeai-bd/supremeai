#!/usr/bin/env python3
"""Zero-Downtime 3+3 Blue-Green Rollout & Cloudflare KV Switcher.

বাংলা মন্তব্য: ৩টি মেইন + ৩টি ব্যাকআপ (৬টি আলাদা Render অ্যাকাউন্ট, প্রতি অ্যাকাউন্টে ১টি সার্ভিস):
  1. Cloudflare KV থেকে বর্তমান ACTIVE_*_BACKEND পড়া (inactive স্লট = Standby)।
  2. আগে Standby ব্যাকএন্ডে নতুন ভার্সন ডিপ্লয় করা (তখন Active চালু থাকে)।
  3. Standby-এর /health (বা /healthz) 200 OK হলে Cloudflare KV-তে Active পয়েন্টার সুইচ করা।
  4. সুইচ সফল হলে পুরোনো Active ব্যাকএন্ডকেও নতুন ভার্সনে সিঙ্ক-ডিপ্লয় ট্রিগার করা।
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

RENDER_API_BASE = "https://api.render.com/v1"
CF_API_BASE = "https://api.cloudflare.com/client/v4"
TERMINAL_FAIL_STATES = frozenset({"build_failed", "update_failed", "canceled", "deactivated"})


@dataclass(frozen=True)
class BackendSlot:
    name: str
    url: str
    health_path: str
    service_id_env: str
    api_key_env: str


PAIRS: tuple[tuple[str, BackendSlot, BackendSlot], ...] = (
    (
        "ACTIVE_API_BACKEND",
        BackendSlot(
            name="supremeai-api",
            url="https://supremeai-api-ulw0.onrender.com",
            health_path="/healthz",
            service_id_env="RENDER_API_SERVICE_ID",
            api_key_env="RENDER_API_KEY_5",
        ),
        BackendSlot(
            name="supremeai-primary-node",
            url="https://supremeai-primary-node-5xso.onrender.com",
            health_path="/health/live",
            service_id_env="RENDER_CORE_SERVICE_ID",
            api_key_env="RENDER_API_KEY_1",
        ),
    ),
    (
        "ACTIVE_WORKER_BACKEND",
        BackendSlot(
            name="supremeai-worker-node",
            url="https://supremeai-worker-node.onrender.com",
            health_path="/health",
            service_id_env="RENDER_WORKER_SERVICE_ID",
            api_key_env="RENDER_API_KEY_2",
        ),
        BackendSlot(
            name="supremeai-scraper-node",
            url="https://supremeai-scraper-node.onrender.com",
            health_path="/health",
            service_id_env="RENDER_SCRAPER_SERVICE_ID",
            api_key_env="RENDER_API_KEY_3",
        ),
    ),
    (
        "ACTIVE_MCP_BACKEND",
        BackendSlot(
            name="supremeai-mcp-tower-live",
            url="https://supremeai-mcp-tower-live.onrender.com",
            health_path="/health",
            service_id_env="RENDER_MCP_SERVICE_ID",
            api_key_env="RENDER_API_KEY_PAYKARI",
        ),
        BackendSlot(
            name="supremeai-mcp-tower",
            url="https://supremeai-mcp-tower.onrender.com",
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
    if normalized == slot_b.url.rstrip("/"):
        return slot_a, slot_b
    return slot_b, slot_a


def _kv_url(account_id: str, namespace_id: str, key: str) -> str:
    return f"{CF_API_BASE}/accounts/{account_id}/storage/kv/namespaces/{namespace_id}/values/{key}"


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


def write_kv_value(account_id: str, namespace_id: str, token: str, key: str, value: str) -> bool:
    req = urllib.request.Request(
        _kv_url(account_id, namespace_id, key),
        data=value.encode("utf-8"),
        method="PUT",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "text/plain"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(f"Switched {key} -> {value} (CF KV HTTP {resp.status})")
            return 200 <= resp.status < 300
    except Exception as exc:
        print(f"WARN: KV write failed for {key} -> {value}: {exc}")
        return False


def check_health(slot: BackendSlot, timeout: int = 20) -> bool:
    target = slot.url.rstrip("/") + slot.health_path
    try:
        req = urllib.request.Request(target, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ok = resp.status == 200
            print(f"Health {slot.name} ({target}) -> HTTP {resp.status}")
            return ok
    except Exception as exc:
        print(f"WARN: Health check failed for {slot.name} ({target}): {exc}")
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


def wait_for_render_deploy(
    service_id: str, api_key: str, deploy_id: str, timeout_seconds: int = 180
) -> bool:
    deadline = time.monotonic() + timeout_seconds
    url = f"{RENDER_API_BASE}/services/{service_id}/deploys/{deploy_id}"
    while time.monotonic() < deadline:
        try:
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                status = (json.loads(resp.read().decode("utf-8") or "{}")).get("status", "")
            if status == "live":
                print(f"Render deploy {deploy_id} on {service_id} is LIVE.")
                return True
            if status in TERMINAL_FAIL_STATES:
                print(f"WARN: Render deploy {deploy_id} on {service_id} failed: {status}")
                return False
        except Exception as exc:
            print(f"WARN: Poll error for deploy {deploy_id}: {exc}")
        time.sleep(10)
    print(f"WARN: Timed out waiting for deploy {deploy_id} on {service_id} ({timeout_seconds}s)")
    return False


def _slot_creds(slot: BackendSlot) -> tuple[str, str]:
    return (
        os.environ.get(slot.service_id_env, "").strip(),
        os.environ.get(slot.api_key_env, "").strip(),
    )


def run_rollout(wait_seconds: int = 180) -> int:
    cf_token = os.environ.get("CF_API_TOKEN", "").strip()
    cf_acc = os.environ.get("CF_ACCOUNT_ID", "").strip()
    cf_ns = os.environ.get("CF_KV_NAMESPACE_ID", "").strip()
    if not (cf_token and cf_acc and cf_ns):
        print("Cloudflare KV credentials not configured; skipping Blue-Green rollout.")
        return 0

    for kv_key, slot_a, slot_b in PAIRS:
        current = read_kv_value(cf_acc, cf_ns, cf_token, kv_key)
        standby, old_active = select_standby_and_active(current, slot_a, slot_b)
        print(f"[{kv_key}] active={old_active.name} ({old_active.url}) -> standby={standby.name}")

        # Step 1: Deploy standby first while old_active continues serving traffic.
        sb_id, sb_key = _slot_creds(standby)
        if sb_id and sb_key:
            dep_id = trigger_render_deploy(sb_id, sb_key)
            if dep_id:
                print(f"[{kv_key}] Triggered standby deploy {dep_id} on {standby.name}")
                wait_for_render_deploy(sb_id, sb_key, dep_id, timeout_seconds=wait_seconds)
        else:
            print(f"[{kv_key}] Standby {standby.name} missing Render creds; checking live health only.")

        # Step 2: Verify standby health (200 OK) before switching Cloudflare KV.
        if check_health(standby):
            switched = write_kv_value(cf_acc, cf_ns, cf_token, kv_key, standby.url)
            # Step 3: Sync old_active to the new version after traffic has moved to standby.
            if switched:
                old_id, old_key = _slot_creds(old_active)
                if old_id and old_key:
                    sync_id = trigger_render_deploy(old_id, old_key)
                    print(f"[{kv_key}] Synced old active {old_active.name}: deploy={sync_id}")
        else:
            # Fail-safe: keep or restore old_active if standby is unhealthy.
            if check_health(old_active):
                print(f"[{kv_key}] Standby unhealthy; keeping active on {old_active.name}")
                if (current or "").strip().rstrip("/") != old_active.url.rstrip("/"):
                    write_kv_value(cf_acc, cf_ns, cf_token, kv_key, old_active.url)
            else:
                print(f"WARN: [{kv_key}] Both slots failed health check; leaving KV untouched.")
    return 0


def self_test() -> int:
    assert len(PAIRS) == 3, f"Expected 3 Blue-Green pairs, got {len(PAIRS)}"
    for kv_key, slot_a, slot_b in PAIRS:
        sb, act = select_standby_and_active(None, slot_a, slot_b)
        assert sb == slot_b and act == slot_a, f"{kv_key}: default should pick slot_b as standby"
        sb, act = select_standby_and_active(slot_a.url, slot_a, slot_b)
        assert sb == slot_b and act == slot_a, f"{kv_key}: active=A should pick B as standby"
        sb, act = select_standby_and_active(slot_b.url + "/", slot_a, slot_b)
        assert sb == slot_a and act == slot_b, f"{kv_key}: active=B should pick A as standby"
    api_keys = {slot.api_key_env for _, a, b in PAIRS for slot in (a, b)}
    assert len(api_keys) == 6, f"Expected 6 distinct Render API keys (1 per workspace), got {len(api_keys)}"
    print("blue_green_rollout self-test: PASS (3 pairs, 6 distinct workspaces)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="3+3 Zero-Downtime Blue-Green Rollout")
    parser.add_argument("--self-test", action="store_true", help="Run hermetic unit checks")
    parser.add_argument("--wait-seconds", type=int, default=180, help="Standby deploy wait timeout")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    return run_rollout(wait_seconds=args.wait_seconds)


if __name__ == "__main__":
    sys.exit(main())
