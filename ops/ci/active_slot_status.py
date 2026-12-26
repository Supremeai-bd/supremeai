#!/usr/bin/env python3
"""Active Backend Slot (Slot A Primary vs Slot B Backup) Status Reporter for GitHub Step Summary.

# বাংলা মন্তব্য: ৪টি মেইন ব্যাকএন্ডের (Core, Worker, MCP Tower, Tiny Brain) কোন স্লট
# (Slot A Primary নাকি Slot B Backup) এখন লাইভ চলছে তা `config/service_registry.yaml`
# থেকে পড়ে HTTP health প্রোব করে `$GITHUB_STEP_SUMMARY`-তে টেবিল আকারে দেখায়।
"""
from __future__ import annotations

import argparse
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = REPO_ROOT / "config" / "service_registry.yaml"

SLOT_PAIRS: tuple[tuple[str, str, str, str], ...] = (
    ("API / Gateway", "api_blue", "api_green", "ACTIVE_API_BACKEND"),
    ("Worker", "worker_blue", "worker_green", "ACTIVE_WORKER_BACKEND"),
    ("MCP Tower", "mcp_blue", "mcp_green", "ACTIVE_MCP_BACKEND"),
    ("Tiny AI Brain", "brain", "", ""),
)


def _read_cloudflare_kv(key: str, timeout: int = 8) -> str:
    """Read active Blue-Green pointer from canonical Cloudflare KV (P1-5)."""
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    ns_id = os.environ.get("CLOUDFLARE_KV_NAMESPACE_ID", "").strip()
    if not (token and account_id and ns_id and key):
        return ""
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/storage/kv/namespaces/{ns_id}/values/{key}"
    try:
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Bearer {token}", "User-Agent": "supremeai-slot-status/1.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace").strip()
    except Exception:
        return ""


def _load_services() -> dict[str, dict[str, Any]]:
    data = yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8")) or {}
    return data.get("services") or {}


def _probe_url(url: str, timeout: int = 8) -> str:
    if not url:
        return "—"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "supremeai-slot-status/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:  # nosec B310 - HTTPS registry health probe only
            return f"✅ HTTP {r.status}"
    except urllib.error.HTTPError as exc:
        return f"⚠️ HTTP {exc.code}"
    except Exception:
        return "❌ unreachable"


def build_summary_markdown(*, dry_run: bool = False) -> str:
    services = _load_services()
    lines = [
        "### 🔀 Active Backend Slot Status (Slot A Primary vs Slot B Backup)",
        "",
        "| Backend Role | Active Slot | Slot A (Primary) | Slot B (Backup) |",
        "|---|---|---|---|",
    ]
    for role, slot_a_key, slot_b_key, active_env in SLOT_PAIRS:
        svc_a = services.get(slot_a_key) or {}
        svc_b = services.get(slot_b_key) or {} if slot_b_key else {}

        url_a = (svc_a.get("production_url") or "").rstrip("/")
        health_a = svc_a.get("health_path") or "/health"
        url_b = (svc_b.get("production_url") or "").rstrip("/")
        health_b = svc_b.get("health_path") or "/health"

        active_val = ""
        if active_env:
            if not dry_run:
                active_val = _read_cloudflare_kv(active_env)
            if not active_val:
                active_val = (os.environ.get(active_env) or "").strip()

        if not slot_b_key:
            active_label = f"`Dedicated ({slot_a_key})`"
        elif not active_val:
            # বাংলা মন্তব্য (P1-5): KV বা env-এ মান না থাকলে ভুয়া Slot A নয়, সৎ UNKNOWN দেখাবে।
            active_label = "`UNKNOWN`"
        elif (url_b and active_val.rstrip("/") == url_b) or active_val.lower() in {slot_b_key, "backup", "slot_b", "b"}:
            active_label = f"`Slot B ({slot_b_key})`"
        elif (url_a and active_val.rstrip("/") == url_a) or active_val.lower() in {slot_a_key, "primary", "slot_a", "a"}:
            active_label = f"`Slot A ({slot_a_key})`"
        else:
            active_label = f"`UNKNOWN ({active_val[:40]})`"

        status_a = "dry-run" if dry_run else _probe_url(f"{url_a}{health_a}" if url_a else "")
        status_b = (
            "— (dedicated)"
            if not slot_b_key
            else ("dry-run" if dry_run else _probe_url(f"{url_b}{health_b}" if url_b else ""))
        )

        lines.append(
            f"| **{role}** | {active_label} | `{slot_a_key}` ({status_a}) | "
            f"{f'`{slot_b_key}` ({status_b})' if slot_b_key else status_b} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Report active backend slots to GitHub Step Summary.")
    ap.add_argument("--dry-run", action="store_true", help="Skip live HTTP probes")
    args = ap.parse_args(argv)

    md = build_summary_markdown(dry_run=args.dry_run)
    print(md)

    gh_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh_summary:
        with open(gh_summary, "a", encoding="utf-8") as fh:
            fh.write(md + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
