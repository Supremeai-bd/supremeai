"""Forward platform alerts to the Studio alert hub (admin → Services & Health → Alerts).

বাংলা মন্তব্য: Studio edge `/api/internal/alerts` অ্যালার্টকে অ্যাডমিনের বেছে নেওয়া
চ্যানেলে (Telegram / Discord / Slack / webhook) পাঠায় ও ইতিহাসে রাখে। এখান থেকে শুধু
best-effort POST — ব্যর্থ হলে লগ করে চুপচাপ ফিরে আসে, অনুরোধ কখনো আটকায় না।
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
from loguru import logger

DEFAULT_INGEST_URL = "https://supremeai-studio.pages.dev/api/internal/alerts"
_TIMEOUT_S = 8.0

# বাংলা (audit roadmap Phase 1.3 — centralized endpoint resolution, 2026-12-28):
# ops/ops/send_alert.py-এর মতোই: hardcoded default শেষ fallback মাত্র। প্রথমে
# ALERT_INGEST_URL env, পরে deployment-config SSOT manifest
# (`ssot_public_gateway`, ops/ci/sync_deployment_config.py --write দিয়ে তৈরি),
# সবশেষে frozen default। Deployed core image-এ manifest না থাকলে নীরবে
# default-এ ফেরা হয় — best-effort forwarder-এর চুক্তি অনুযায়ী (কখনো fail নয়)।
MANIFEST_PATH = (
    Path(__file__).resolve().parents[3] / "api-schemas" / "generated" / "public_endpoints.json"
)


def resolve_ingest_url(env_value: str = "", manifest_path: Path | None = None) -> str:
    """Resolve the alert ingest URL: env override > SSOT manifest > frozen default."""
    candidate = (env_value or "").strip()
    if candidate:
        return candidate
    try:
        manifest = json.loads((manifest_path or MANIFEST_PATH).read_text(encoding="utf-8"))
        gateway = str(manifest.get("ssot_public_gateway", "")).strip()
        if gateway.startswith("https://"):
            return gateway.rstrip("/") + "/internal/alerts"
    except (OSError, ValueError, AttributeError):
        pass
    return DEFAULT_INGEST_URL

_LEVEL_TO_SEVERITY = {
    "critical": "critical",
    "fatal": "critical",
    "error": "critical",
    "warning": "warning",
    "warn": "warning",
}


def severity_for_level(level: str) -> str:
    """Map a free-form log level to the hub's info / warning / critical."""
    return _LEVEL_TO_SEVERITY.get((level or "").strip().lower(), "info")


def build_payload(
    severity: str, source: str, title: str, body: str | None = None, dedupe_key: str | None = None
) -> dict:
    payload = {
        "severity": severity if severity in ("info", "warning", "critical") else "info",
        "source": (source or "core")[:60],
        "title": (title or "Alert")[:200],
    }
    if body:
        payload["body"] = body[:2000]
    if dedupe_key:
        payload["dedupeKey"] = dedupe_key[:200]
    return payload


async def forward_alert(
    severity: str,
    source: str,
    title: str,
    body: str | None = None,
    dedupe_key: str | None = None,
    token: str | None = None,
) -> bool:
    """POST one alert to the hub. Returns True when the hub accepted it."""
    if token is None:
        from core.config import settings

        token = settings.supremeai_api_token
    if not token:
        logger.debug("alert_forwarder: no SUPREMEAI_API_TOKEN, alert kept local only")
        return False
    url = resolve_ingest_url(os.getenv("ALERT_INGEST_URL", ""))
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
            res = await client.post(
                url,
                json=build_payload(severity, source, title, body, dedupe_key),
                headers={"Authorization": f"Bearer {token}"},
            )
        if res.status_code >= 400:
            logger.warning(f"alert_forwarder: hub returned HTTP {res.status_code}")
            return False
        return True
    except httpx.HTTPError as exc:
        logger.warning(f"alert_forwarder: hub unreachable ({type(exc).__name__})")
        return False
