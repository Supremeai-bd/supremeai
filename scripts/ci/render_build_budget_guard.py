#!/usr/bin/env python3
"""
Render Build Budget Guard (Zero Infrastructure Cost Protection)
Protects configured Render accounts against exceeding the free-tier 500 build-minute limit.

If a service's estimated monthly build usage reaches threshold (default: 450 mins):
  -> Automatically toggles autoDeploy to "no" via Render API
  -> Prevents uncontrolled auto-build runs on git push

# বাংলা মন্তব্য (#2370): render.yaml-এ autoDeploy: false — GitHub Actions
# (`_cd-deploy.yml` + `plan_render_deploys.py`) নিজেই সিলেক্টিভ ডিপ্লয় চালায়।
# তাই বাজেট সীমার নিচে থাকলেও গার্ড কখনোই autoDeploy="yes" চালু করে না;
# যদি "yes" পাওয়া যায় তবে কেবল drift warning দেয়। API ত্রুটিতে 0.0 বানিয়ে
# "Safe posture" দেখানো হয় না — UNKNOWN হিসেবে স্কিপ হয়।
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# বাংলা: standalone/importlib ও package উভয় entrypoint-এ একই resolver/client reuse।
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from render_client import RenderClient
    from render_service_keys import load_registry, resolve_api_key, resolve_api_key_env
else:
    from scripts.ci.render_service_keys import (
        load_registry,
        resolve_api_key,
        resolve_api_key_env,
    )
    from scripts.lib.render_client import RenderClient

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

BUILD_MINUTE_THRESHOLD = 450.0  # Max safe minutes out of 500 monthly free tier

# Render caps a deploys page at 100; 12 pages covers a 1200-deploy month,
# far beyond any observed retry-fail volume (#2811 window class).
DEPLOY_WINDOW_PAGE_SIZE = 100
DEPLOY_WINDOW_MAX_PAGES = 12


def _unwrap_deploy(item):
    """Render lists deploys as {"deploy": {...}} — tolerate both envelopes."""
    if not isinstance(item, dict):
        return {}
    dep = item.get("deploy")
    return dep if isinstance(dep, dict) else item


def sum_month_build_seconds(deploys, month_start):
    """Pure: sum durations of deploys started within [month_start, *).

    Returns (total_seconds, deploy_count, saw_pre_month). ``saw_pre_month``
    flags that the newest-first stream has reached back past the month start
    (the pagination stop rule; see the #2811 window class).
    """
    total_seconds = 0.0
    deploy_count = 0
    saw_pre_month = False
    for item in deploys:
        dep = _unwrap_deploy(item)
        created_at_str = dep.get("createdAt")
        finished_at_str = dep.get("finishedAt")
        if not created_at_str or not finished_at_str:
            continue
        try:
            created_at = datetime.fromisoformat(str(created_at_str).replace("Z", "+00:00"))
            finished_at = datetime.fromisoformat(str(finished_at_str).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            continue
        if created_at < month_start:
            saw_pre_month = True
            continue
        if created_at.year == month_start.year and created_at.month == month_start.month:
            duration = (finished_at - created_at).total_seconds()
            if duration > 0:
                total_seconds += duration
                deploy_count += 1
    return total_seconds, deploy_count, saw_pre_month


SERVICES = [
    {
        # বাংলা মন্তব্য (#1534): key_env/fallback_key জোড়া সরে গেছে — কি-নাম ও alias
        # একমাত্র registry SSOT এ (DRY); role দিয়ে resolve_api_key কল হয়।
        "role": "core",
        "name": "supremeai-primary-node",
        "svc_env": "RENDER_PRIMARY_SVC_ID",
        "default_svc": "srv-dau7c9ek1f9s73almn0g"
    },
    {
        "role": "worker",
        "name": "supremeai-worker-node",
        "svc_env": "RENDER_WORKER_SVC_ID",
        "default_svc": "srv-dabm7evqj5pc738jkf30"
    },
    {
        "role": "scraper",
        "name": "supremeai-scraper-node",
        "svc_env": "RENDER_SCRAPER_SVC_ID",
        "default_svc": "srv-dabm7gfqj5pc738jkicg"
    },
    {
        # বাংলা মন্তব্য (#1506 A3): retired supremeai-mcp-tower (KEY_4, srv-dbv1…) নয় —
        # live সার্ভিস Paykari অ্যাকাউন্টে; ID শুধু env থেকে (হার্ডকোড retired ID বাদ)।
        # কি এখন SSOT: registry services.mcp → RENDER_API_PAYKARI (alias KEY_PAYKARI)।
        "role": "mcp",
        "name": "supremeai-mcp-tower-live",
        "svc_env": "RENDER_MCP_SERVICE_ID",
        "default_svc": None
    },
    {
        # বাংলা মন্তব্য (#1534): brain সার্ভিসও এখন বাজেট কভারে (registry services.brain
        # → RENDER_API_KEY_6); ID শুধু env (হার্ডকোড নয়) — না থাকলে সৎ-স্কিপ।
        "role": "brain",
        "name": "supremeai-brain-node",
        "svc_env": "RENDER_BRAIN_SERVICE_ID",
        "default_svc": None
    },
    {
        # বাংলা মন্তব্য (#2370): api (supremeai-api) বাজেট কভারে — registry
        # services.api → RENDER_API_KEY_5; ID শুধু env (হার্ডকোড নয়)।
        "role": "api",
        "name": "supremeai-api",
        "svc_env": "RENDER_API_SERVICE_ID",
        "default_svc": None
    }
]


def _resolve_service_id(svc_cfg: dict, registry: dict, env: dict[str, str]) -> str | None:
    """Resolve Render service ID from registry canonical/alias env names first."""
    # বাংলা মন্তব্য (#2370): _cd-deploy.yml canonical RENDER_<ROLE>_SERVICE_ID পাস করে;
    # তাই registry canonical → alias → legacy svc_env → default_svc ক্রমে খোঁজা হয়।
    spec = registry.get(svc_cfg["role"]) or {}
    candidates: list[str] = []
    canonical = spec.get("canonical_service_id_env")
    if isinstance(canonical, str) and canonical:
        candidates.append(canonical)
    aliases = spec.get("service_id_aliases")
    if isinstance(aliases, list):
        candidates.extend(a for a in aliases if isinstance(a, str) and a)
    svc_env = svc_cfg["svc_env"]
    candidates.extend((svc_env, svc_env.replace("_SVC_ID", "_SERVICE_ID")))
    for name in dict.fromkeys(candidates):
        value = (env.get(name) or "").strip()
        if value:
            return value
    return svc_cfg["default_svc"]


def _measure_monthly_build_minutes(api_key: str, service_id: str) -> float | None:
    """Measure month-to-date build minutes, returning None on Render API error."""
    now = datetime.now(timezone.utc)
    month_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)

    deploys = []
    try:
        client = RenderClient(api_key=api_key)
        for page in client.paginate(
            f"/services/{service_id}/deploys",
            page_size=DEPLOY_WINDOW_PAGE_SIZE,
            max_pages=DEPLOY_WINDOW_MAX_PAGES,
        ):
            deploys.extend(page)
            _, _, saw_pre_month = sum_month_build_seconds(page, month_start)
            if saw_pre_month or len(page) < DEPLOY_WINDOW_PAGE_SIZE:
                break
    except Exception as e:
        print(f"  ⚠️ Warning: Unable to fetch deploys for service {service_id}: {e}")
        return None

    total_seconds, _count, _sat = sum_month_build_seconds(deploys, month_start)
    return total_seconds / 60.0


def calculate_monthly_build_minutes(api_key: str, service_id: str) -> float:
    """Calculate total build minutes used in the current calendar month.

    Cursor-paginates until the month window is saturated instead of reading a
    fixed first page (#2811 window class): a truncated window under-counts
    month-to-date burn during retry-fail loops and can present a false safe
    posture to the autoDeploy toggle below.
    """
    measured = _measure_monthly_build_minutes(api_key, service_id)
    return 0.0 if measured is None else measured


def set_auto_deploy(api_key: str, service_id: str, enable: bool) -> bool:
    """Toggle autoDeploy on Render service via REST API."""
    target_value = "yes" if enable else "no"

    try:
        data = RenderClient(api_key=api_key).update_service(
            service_id, {"autoDeploy": target_value}
        )
        return data.get("autoDeploy") == target_value
    except Exception as e:
        print(f"  ❌ Error toggling autoDeploy={target_value} on {service_id}: {e}")
        return False


def get_service_info(api_key: str, service_id: str) -> dict | None:
    try:
        return RenderClient(api_key=api_key).get_service(service_id)
    except Exception:
        return None


def _apply_budget_policy(
    role: str,
    name: str,
    key: str,
    svc_id: str,
    current_auto_deploy: str,
    minutes_used: float,
    threshold: float,
) -> str:
    """Disable autoDeploy on overrun; never re-enable native autoDeploy (#2370)."""
    if minutes_used >= threshold:
        print(f"  🚨 USAGE EXCEEDED THRESHOLD ({minutes_used:.1f} >= {threshold}m)!")
        if current_auto_deploy != "yes":
            print("  ℹ️ autoDeploy is already disabled. Safe.")
            return "none"
        print("  🔒 Disabling autoDeploy to prevent quota overrun...")
        if set_auto_deploy(key, svc_id, enable=False):
            print("  ✅ autoDeploy successfully DISABLED.")
            return "disabled"
        return "failed_disable"

    remaining = threshold - minutes_used
    print(f"  ✅ Safe posture ({remaining:.1f} mins remaining before cap).")
    # বাংলা মন্তব্য (#2370): কখনোই autoDeploy="yes" চালু করা হবে না — render.yaml
    # autoDeploy: false ঘোষণা করে এবং GitHub Actions সিলেক্টিভ ডিপ্লয় চালায়।
    if current_auto_deploy == "yes":
        print(
            f"::warning::[{role}] {name} has native autoDeploy='yes' "
            "(render.yaml declares autoDeploy=false; rebuilds on every main commit)."
        )
        return "auto_deploy_drift"
    print("  ℹ️ autoDeploy stays disabled (GitHub Actions owns selective deploy).")
    return "none"


def run_guard(threshold: float = BUILD_MINUTE_THRESHOLD) -> dict[str, dict]:
    results = {}
    registry = load_registry()
    print(f"🛡️ Running Render Build Budget Guard (Threshold: {threshold} mins / account)...")

    for svc_cfg in SERVICES:
        role = svc_cfg["role"]
        name = svc_cfg["name"]
        # বাংলা মন্তব্য (#1534): SSOT রেজলভ — canonical → aliases; key_env হলো যে
        # env-নাম থেকে এল (দৃশ্যমানতা), না পেলে None → সৎ-স্কিপ (ভুল কি নয়)।
        key_env = resolve_api_key_env(os.environ, role, registry=registry)
        key = resolve_api_key(os.environ, role, registry=registry)
        svc_id = _resolve_service_id(svc_cfg, registry, os.environ)

        print(f"\n[{role}] {name} (ID: {svc_id})")
        if not svc_id:
            print(f"  ⚠️ Skipping: Missing service ID ({svc_cfg['svc_env']})")
            continue
        if not key:
            print(f"  ⚠️ Skipping: Missing API Key ({key_env or 'registry ' + role + ' → None'})")
            continue

        svc_info = get_service_info(key, svc_id)
        current_auto_deploy = svc_info.get("autoDeploy", "unknown") if svc_info else "unknown"

        minutes_used = _measure_monthly_build_minutes(key, svc_id)
        print(f"  Current autoDeploy State: {current_auto_deploy}")
        if minutes_used is None:
            print("  ⚠️ Estimated Build Usage: UNKNOWN / 500 mins (API error; no autoDeploy mutation).")
            results[role] = {
                "name": name,
                "minutes_used": None,
                "auto_deploy": current_auto_deploy,
                "action": "skipped_api_error",
            }
            continue

        print(f"  Estimated Build Usage (Current Month): {minutes_used:.2f} / 500 mins")
        action = _apply_budget_policy(
            role, name, key, svc_id, current_auto_deploy, minutes_used, threshold
        )
        results[role] = {
            "name": name,
            "minutes_used": round(minutes_used, 2),
            "auto_deploy": current_auto_deploy,
            "action": action,
        }

    return results


if __name__ == "__main__":
    guard_results = run_guard()
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path and os.path.exists(summary_path):
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write("\n### 🛡️ Render Build Budget Guard Report\n\n")
            f.write("| Node | Service | Monthly Build Mins | AutoDeploy State | Action |\n")
            f.write("|---|---|---|---|---|\n")
            for role, r in guard_results.items():
                usage = "UNKNOWN" if r["minutes_used"] is None else f"{r['minutes_used']}m"
                f.write(f"| {role} | {r['name']} | {usage} / 500m | {r['auto_deploy']} | {r['action']} |\n")
    sys.exit(0)
