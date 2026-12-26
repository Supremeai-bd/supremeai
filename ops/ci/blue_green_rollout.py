#!/usr/bin/env python3
"""Zero-Downtime 3+3 Blue-Green Rollout (Fire-and-Forget + Cloudflare Worker Cron).

বাংলা মন্তব্য: ৩টি মেইন + ৩টি ব্যাকআপ (৬টি আলাদা Render অ্যাকাউন্ট, প্রতি অ্যাকাউন্টে ১টি সার্ভিস):
  1. `config/service_registry.yaml` (SSOT) ও env var থেকে ৩টি জোড়ার URL ও হেলথ পাথ লোড করা।
  2. Cloudflare KV থেকে বর্তমান ACTIVE_*_BACKEND পড়া (inactive স্লট = Standby)।
  3. GitHub Actions-এ ০ মিনিট পোলিং: পূর্ণ commit SHA-তে Standby Render deploy ট্রিগার করে
     deploy ID নিশ্চিত হলে Cloudflare KV-তে compare-and-switch intent লেখা।
  4. Cloudflare Worker Cron (`*/2 * * * *`) Standby health ও `/release` commit যাচাই করে,
     active pointer পুনরায় পরীক্ষা করে তারপর সুইচ ও পুরোনো Active-এ sync deploy ট্রিগার করে।
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from cloudflare_accounts import CloudflareApi, load_config as load_cloudflare_config, resolve_account  # noqa: E402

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
    except ImportError as exc:
        raise RuntimeError("PyYAML is required to read the Blue-Green service registry") from exc
    if not REGISTRY_PATH.is_file():
        raise RuntimeError("Blue-Green service registry is missing")
    try:
        data = yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError("Blue-Green service registry is invalid") from exc
    services = data.get("services") if isinstance(data, dict) else None
    if not isinstance(services, dict) or not services:
        raise RuntimeError("Blue-Green service registry must contain a non-empty services mapping")
    return services


RENDER_HOST_SUFFIX = "." + ".".join(("onrender", "com"))


def _normalize_backend_url(value: str | None) -> str | None:
    """Normalize a direct Render origin; refuse redirects, credentials, or custom paths."""
    if value is None or not value.strip():
        return None
    try:
        parsed = urlsplit(value.strip())
        hostname = parsed.hostname or ""
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid Blue-Green backend URL") from exc
    if (
        parsed.scheme != "https"
        or not hostname.endswith(RENDER_HOST_SUFFIX)
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Blue-Green backends must be direct HTTPS Render origins")
    return f"https://{hostname.lower()}"


def _validate_health_path(value: object) -> str:
    path = value if isinstance(value, str) else ""
    if not re.fullmatch(r"/(?!/)[A-Za-z0-9/_-]+", path):
        raise ValueError("Blue-Green health path must be an absolute local path")
    return path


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
    if not isinstance(entry, dict):
        raise ValueError(f"Blue-Green registry entry is invalid: {key}")
    raw_url = os.environ.get(url_env, "").strip() or entry.get("production_url") or ""
    if not isinstance(raw_url, str):
        raise ValueError(f"Blue-Green registry URL is invalid: {key}")
    url = _normalize_backend_url(raw_url) or ""
    health_path = _validate_health_path(
        health_path_override or entry.get("liveness_path") or entry.get("health_path") or default_health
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
                "api_blue",
                default_name="supremeai-api-blue",
                default_health="/healthz",
                url_env="RENDER_API_URL",
                service_id_env="RENDER_API_SERVICE_ID",
                api_key_env="RENDER_API_KEY_5",
            ),
            _slot_from_registry(
                svcs,
                "api_green",
                default_name="supremeai-api-green",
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
                "worker_blue",
                default_name="supremeai-worker-blue",
                default_health="/health",
                url_env="RENDER_WORKER_URL",
                service_id_env="RENDER_WORKER_SERVICE_ID",
                api_key_env="RENDER_API_KEY_2",
            ),
            _slot_from_registry(
                svcs,
                "worker_green",
                default_name="supremeai-worker-green",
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
                "mcp_blue",
                default_name="supremeai-mcp-blue",
                default_health="/health",
                url_env="RENDER_MCP_URL",
                service_id_env="RENDER_MCP_SERVICE_ID",
                api_key_env="RENDER_API_KEY_PAYKARI",
            ),
            _slot_from_registry(
                svcs,
                "mcp_green",
                default_name="supremeai-mcp-green",
                default_health="/health",
                url_env="RENDER_MCP_BACKUP_URL",
                service_id_env="RENDER_MCP_BACKUP_SERVICE_ID",
                api_key_env="RENDER_API_KEY_4",
            ),
        ),
    )


def select_standby_and_active(
    current_active_url: str | None, slot_a: BackendSlot, slot_b: BackendSlot
) -> tuple[BackendSlot, BackendSlot]:
    """Return (standby_slot, old_active_slot), failing closed on an unknown pointer."""
    slot_a_url = _normalize_backend_url(slot_a.url)
    slot_b_url = _normalize_backend_url(slot_b.url)
    current_url = _normalize_backend_url(current_active_url)
    if not slot_a_url or not slot_b_url or slot_a_url == slot_b_url:
        raise ValueError("Blue-Green slots must have distinct configured Render origins")
    if current_url is None or current_url == slot_a_url:
        # Missing pointer is the documented initial state: slot A remains the default active.
        return slot_b, slot_a
    if current_url == slot_b_url:
        return slot_a, slot_b
    raise ValueError("Current KV pointer is not one of the configured Blue-Green slots")


def build_pending_rollout_payload(
    kv_key: str,
    standby: BackendSlot,
    old_active: BackendSlot,
    deploy_id: str,
    target_sha: str,
    old_active_service_id: str,
    expected_active_url: str | None,
) -> dict[str, str]:
    """Build the fail-closed payload consumed by the Cloudflare Worker Cron."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", deploy_id):
        raise ValueError("A valid Render deploy ID is required")
    if not re.fullmatch(r"[0-9a-f]{40}", target_sha):
        raise ValueError("A full expected commit SHA is required")
    normalized_standby = _normalize_backend_url(standby.url)
    normalized_old_active = _normalize_backend_url(old_active.url)
    normalized_expected_active = _normalize_backend_url(expected_active_url)
    if normalized_expected_active is None:
        raise ValueError("Active pointer must be initialized before queuing a rollout")
    if normalized_standby is None or normalized_old_active is None:
        raise ValueError("Both Blue-Green slots must have configured Render origins")
    if normalized_expected_active != normalized_old_active:
        raise ValueError("Expected active pointer does not match the selected old-active slot")
    return {
        "kv_key": kv_key,
        "standby_name": standby.name,
        "standby_url": normalized_standby,
        "standby_health": _validate_health_path(standby.health_path),
        "old_active_url": normalized_old_active,
        # Compare-and-swap intent: the Cron may switch only if the active pointer
        # still equals the value observed before this deploy was triggered.
        "expected_active_url": normalized_expected_active,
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
        with urllib.request.urlopen(req, timeout=15) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
            return resp.read().decode("utf-8").strip() or None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        # Only 404 means "not initialized"; outages/auth failures must never
        # be mistaken for an empty active pointer.
        raise RuntimeError(f"Cloudflare KV read failed for {key} (HTTP {exc.code})") from exc
    except Exception as exc:
        raise RuntimeError(f"Cloudflare KV read failed for {key} ({type(exc).__name__})") from exc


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
        with urllib.request.urlopen(req, timeout=15) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
            print(f"KV PUT {key} (CF KV HTTP {resp.status})")
            return 200 <= resp.status < 300
    except Exception as exc:
        print(f"WARN: KV write failed for {key} ({type(exc).__name__})")
        return False


_REUSABLE_DEPLOY_STATES = frozenset(
    {"created", "queued", "build_in_progress", "update_in_progress", "pre_deploy_in_progress", "live"}
)


def _find_active_deploy_for_sha(service_id: str, api_key: str, target_sha: str) -> str | None:
    req = urllib.request.Request(
        f"{RENDER_API_BASE}/services/{service_id}/deploys?limit=3",
        method="GET",
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
            items = json.loads(resp.read().decode("utf-8") or "[]")
    except Exception:
        return None
    if not isinstance(items, list):
        return None
    for item in items:
        rec = item.get("deploy", item) if isinstance(item, dict) else {}
        if not isinstance(rec, dict):
            continue
        commit = rec.get("commit") if isinstance(rec.get("commit"), dict) else {}
        sha = str(commit.get("id") or "")
        status = str(rec.get("status") or "")
        deploy_id = rec.get("id")
        if (
            sha == target_sha
            and status in _REUSABLE_DEPLOY_STATES
            and isinstance(deploy_id, str)
            and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", deploy_id)
        ):
            return deploy_id
    return None


def trigger_render_deploy(service_id: str, api_key: str, target_sha: str) -> str | None:
    if (
        not re.fullmatch(r"srv-[a-z0-9]+", service_id)
        or not api_key
        or not re.fullmatch(r"[0-9a-f]{40}", target_sha)
    ):
        return None
    req = urllib.request.Request(
        f"{RENDER_API_BASE}/services/{service_id}/deploys",
        data=json.dumps({"clearCache": "do_not_clear", "commitId": target_sha}).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
            payload = json.loads(resp.read().decode("utf-8") or "{}")
        record = payload.get("deploy", payload) if isinstance(payload, dict) else {}
        deploy_id = record.get("id") if isinstance(record, dict) else None
        if isinstance(deploy_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", deploy_id):
            return deploy_id
    except Exception as exc:
        print(f"WARN: Render deploy trigger failed for {service_id} ({type(exc).__name__}); checking active deploys")
    return _find_active_deploy_for_sha(service_id, api_key, target_sha)


def _slot_creds(slot: BackendSlot) -> tuple[str, str]:
    return (
        os.environ.get(slot.service_id_env, "").strip(),
        os.environ.get(slot.api_key_env, "").strip(),
    )


def resolve_primary_kv_namespace_id(account_id: str, token: str, expected_id: str = "") -> str:
    """Read the canonical primary KV ID from Wrangler and verify its account.

    ``CLOUDFLARE_KV_NAMESPACE_ID`` is only a legacy consistency assertion; it
    can never redirect the rollout to a different namespace. Replica bindings
    use distinct IDs and are not candidates for the primary pointer store.
    """
    config = load_cloudflare_config()
    worker = config.get("workers", {}).get("supremeai-core-edge", {})
    worker_dir = worker.get("dir") if isinstance(worker, dict) else None
    if not isinstance(worker_dir, str) or not worker_dir:
        raise RuntimeError("core-edge Wrangler directory is not configured")

    wrangler_path = Path(__file__).resolve().parents[2] / worker_dir / "wrangler.toml"
    wrangler = tomllib.loads(wrangler_path.read_text(encoding="utf-8"))
    matches = [item for item in wrangler.get("kv_namespaces", [])
               if isinstance(item, dict) and item.get("binding") == "SUPREMEAI_KV"]
    if len(matches) != 1:
        raise RuntimeError("core-edge must have exactly one SUPREMEAI_KV Wrangler binding")
    namespace_id = matches[0].get("id")
    if not isinstance(namespace_id, str) or not re.fullmatch(r"[0-9a-f]{32}", namespace_id):
        raise RuntimeError("primary SUPREMEAI_KV Wrangler ID is invalid")
    if expected_id and expected_id != namespace_id:
        raise RuntimeError("CLOUDFLARE_KV_NAMESPACE_ID does not match the primary Wrangler ID")

    account_env = {"CLOUDFLARE_ACCOUNT_ID": account_id, "CLOUDFLARE_API_TOKEN": token}
    account = resolve_account(config, "primary", account_env)
    if not account.usable or account.account_id != account_id:
        raise RuntimeError("primary Cloudflare account credentials are invalid")
    if not CloudflareApi(account).has_kv_namespace(namespace_id):
        raise RuntimeError("primary Wrangler KV namespace does not belong to the configured account")
    return namespace_id


def run_rollout() -> int:
    cf_token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    cf_acc = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    expected_ns = os.environ.get("CLOUDFLARE_KV_NAMESPACE_ID", "").strip()
    if not (cf_token and cf_acc):
        print("::error::Blue-Green rollout requires Cloudflare account credentials.")
        return 1
    try:
        cf_ns = resolve_primary_kv_namespace_id(cf_acc, cf_token, expected_ns)
    except Exception as exc:  # noqa: BLE001 — do not expose API response text or account details
        print(f"::error::Blue-Green KV namespace resolution failed ({type(exc).__name__}).")
        return 1

    target_sha = os.environ.get("GITHUB_SHA", "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", target_sha):
        print("::error::Blue-Green rollout requires the full GITHUB_SHA.")
        return 1
    try:
        pairs = build_pairs()
    except (RuntimeError, ValueError) as exc:
        print(f"::error::Blue-Green service configuration unavailable ({type(exc).__name__}).")
        return 1

    failures = 0
    for kv_key, slot_a, slot_b in pairs:
        try:
            if not slot_a.url:
                raise ValueError("primary backend URL is missing")
            current = _normalize_backend_url(read_kv_value(cf_acc, cf_ns, cf_token, kv_key))

            if current is None:
                # Initialize from the documented primary slot first. A later run
                # can then attach explicit compare-and-switch intent to a real value.
                if not write_kv_value(cf_acc, cf_ns, cf_token, kv_key, slot_a.url):
                    raise RuntimeError("active-pointer initialization failed")
                continue

            if not slot_b.url:
                if current != slot_a.url:
                    raise ValueError("active pointer is not the configured primary backend")
                continue

            standby, old_active = select_standby_and_active(current, slot_a, slot_b)
            print(f"[{kv_key}] active={old_active.name} -> standby={standby.name} (fire-and-forget)")

            standby_id, standby_key = _slot_creds(standby)
            if not re.fullmatch(r"srv-[a-z0-9]+", standby_id) or not standby_key:
                raise ValueError("standby Render credentials are incomplete")
            deploy_id = trigger_render_deploy(standby_id, standby_key, target_sha)
            if not deploy_id:
                raise RuntimeError("standby deploy was not acknowledged with a deploy ID")

            old_id, _ = _slot_creds(old_active)
            pending_key = f"PENDING_ROLLOUT_{kv_key}"
            payload = build_pending_rollout_payload(
                kv_key=kv_key,
                standby=standby,
                old_active=old_active,
                deploy_id=deploy_id,
                target_sha=target_sha,
                old_active_service_id=old_id,
                expected_active_url=current,
            )
            if not write_kv_value(
                cf_acc,
                cf_ns,
                cf_token,
                pending_key,
                json.dumps(payload),
                ttl=PENDING_ROLLOUT_TTL_SECONDS,
            ):
                raise RuntimeError("pending rollout record was not persisted")
        except (RuntimeError, ValueError, OSError) as exc:
            print(f"::error::[{kv_key}] rollout was not queued ({type(exc).__name__}).")
            failures += 1
    return 1 if failures else 0


def self_test() -> int:
    pairs = build_pairs()
    assert len(pairs) == 3, f"Expected 3 Blue-Green pairs, got {len(pairs)}"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    slot_a = BackendSlot("slot-a", f"https://slot-a{RENDER_HOST_SUFFIX}", "/health", "ID_A", "KEY_A")
    slot_b = BackendSlot("slot-b", f"https://slot-b{RENDER_HOST_SUFFIX}", "/health", "ID_B", "KEY_B")
    sb, act = select_standby_and_active(None, slot_a, slot_b)
    assert sb == slot_b and act == slot_a  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    sb, act = select_standby_and_active(slot_a.url, slot_a, slot_b)
    assert sb == slot_b and act == slot_a  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    sb, act = select_standby_and_active(slot_b.url + "/", slot_a, slot_b)
    assert sb == slot_a and act == slot_b  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    try:
        select_standby_and_active(f"https://unknown{RENDER_HOST_SUFFIX}", slot_a, slot_b)
    except ValueError:
        pass
    else:
        raise AssertionError("unknown active pointer must fail closed")
    payload = build_pending_rollout_payload(
        "ACTIVE_API_BACKEND", sb, act, "dep-123", "a" * 40, "srv-old", slot_b.url
    )
    assert payload["standby_url"] == slot_a.url  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert payload["old_active_service_id"] == "srv-old"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert payload["old_active_key_env"] == "KEY_B"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    api_keys = {slot.api_key_env for _, a, b in pairs for slot in (a, b)}
    assert len(api_keys) == 6, f"Expected 6 distinct Render API keys, got {len(api_keys)}"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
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
