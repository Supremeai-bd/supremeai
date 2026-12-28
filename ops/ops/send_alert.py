#!/usr/bin/env python3
"""Send one alert to the Studio alert hub from CI (e.g. a failed nightly backup).

বাংলা মন্তব্য: শুধু stdlib। টোকেন (SUPREMEAI_API_TOKEN) infisical_bootstrap থেকে আসে।
সবসময় exit 0 — অ্যালার্ট পাঠাতে না পারলে মূল job-এর ফলাফল বদলায় না।

    python ops/runtime/infisical_bootstrap.py python ops/ops/send_alert.py \
        --severity critical --source db-backup --title "Nightly DB backup failed" \
        --body "$RUN_URL" --dedupe db-backup-failed
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_INGEST_URL = "https://supremeai-studio.pages.dev/api/internal/alerts"

# বাংলা (audit roadmap Phase 1.3 — centralized endpoint resolution, 2026-12-28):
# hardcoded default আর ফেলে রাখা হয়নি — প্রথমে deployment-config SSOT manifest
# (ops/ci/sync_deployment_config.py --write দিয়ে তৈরি `ssot_public_gateway`)
# থেকে derive করা হয়, পরে env override, সবশেষে frozen fallback।
MANIFEST_PATH = Path(__file__).resolve().parents[2] / "api-schemas" / "generated" / "public_endpoints.json"


def resolve_ingest_url(env_value: str = "", manifest_path: Path | None = None) -> str:
    """Resolve the alert ingest URL: env override > SSOT manifest > frozen default.

    বাংলা: manifest ভাঙা/অনুপস্থিত হলে নীরবে default-এ ফেরা হয় — এটি একটি
    best-effort evidence রেজোলিউশন, ফেল-ক্লোজ করার দরকার নেই (send_alert
    কখনোই মূল job-এর ফলাফল বদলায় না, মডিউল docstring-এর চুক্তি)।
    """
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--severity", choices=("info", "warning", "critical"), default="warning")
    parser.add_argument("--source", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--body", default="")
    parser.add_argument("--dedupe", default="")
    args = parser.parse_args(argv)

    token = os.getenv("SUPREMEAI_API_TOKEN") or os.getenv("SUPREMEAI_API_KEY") or ""
    if not token:
        print("send_alert: SUPREMEAI_API_TOKEN not available; skipping")
        return 0
    payload = {"severity": args.severity, "source": args.source[:60], "title": args.title[:200]}
    if args.body:
        payload["body"] = args.body[:2000]
    if args.dedupe:
        payload["dedupeKey"] = args.dedupe[:200]
    url = resolve_ingest_url(os.getenv("ALERT_INGEST_URL", ""))
    if not url.startswith("https://"):
        print("send_alert: ALERT_INGEST_URL must be https; skipping")
        return 0
    request = urllib.request.Request(  # noqa: S310 - https enforced above
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as res:  # noqa: S310  # nosec B310 - https enforced above
            print(f"send_alert: hub answered HTTP {res.status}")
    except urllib.error.HTTPError as exc:
        print(f"send_alert: hub returned HTTP {exc.code}")
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"send_alert: hub unreachable ({type(exc).__name__})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
