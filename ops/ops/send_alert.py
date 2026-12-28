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
import sys
import urllib.error
import urllib.request
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from apps.core.services._alert_endpoint import (  # noqa: E402
    DEFAULT_INGEST_URL,
    MANIFEST_PATH,
    resolve_ingest_url,
)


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
