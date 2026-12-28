"""Shared stdlib-only SSOT resolver for the Studio alert ingest endpoint.

বাংলা মন্তব্য: Core (`alert_forwarder.py`) ও CI (`ops/ops/send_alert.py`) উভয়ের জন্য
একক stdlib-only রেজলভার — `httpx`/`loguru` ছাড়াই চলে এবং ডুপ্লিকেট কোড বাদ দেয়।
"""

from __future__ import annotations

import json
from pathlib import Path

DEFAULT_INGEST_URL = "https://supremeai-studio.pages.dev/api/internal/alerts"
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
