#!/usr/bin/env python3
"""Actions quota guard for the SupremeAI Federation (#68 AC4).

Reads the org billing-usage API and exits 1 when the month's Actions minutes
cross the alert threshold (default: 80% of the Free-plan private budget).

# বাংলা মন্তব্য (#1502 ফিক্স ৪): repo **public** হলে GitHub-hosted Actions minutes
# মিটারই হয় না (free/unlimited) — তখন org-billing মিটার পড়া ভুল-সীমায় false alert
# দেয়। তাই প্রথমে repo visibility যাচাই; public হলে verdict
# ``{"applicable": false, "reason": ...}`` সহ exit 0। private হলে আগের পথ
# অপরিবর্তিত। মিটার-অপ্রযোজ্যতা আর "সীমা নেই" এক নয় — concurrency ও Render free
# minutes এখনও সীমিত; সেগুলোর নিজস্ব guard আছে।

Zero-credential-safe: reads GH_TOKEN / GITHUB_TOKEN from env; prints a single
JSON verdict (machine-parseable) plus a human line on stderr.

Usage:
    GH_TOKEN=ghp_xxx python scripts/ops/actions_quota_check.py
    GH_TOKEN=... python scripts/ops/actions_quota_check.py --year 2026 --month 10 --threshold 0.8
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
import urllib.request

ORG_ID = os.environ.get("SUPREMEAI_ORG_ID", "342164125")
REPO = os.environ.get("GITHUB_REPOSITORY", "Supremeai-bd/supremeai")
PLAN_MONTHLY_LIMIT = 2000.0  # Free org: 2,000 Actions minutes/month — private repos মাত্র


def _repo_is_private(token: str, repo: str) -> bool | None:
    """Repo visibility যাচাই; API ব্যর্থ হলে None (caller পুরনো পথে চলবে)।"""
    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "SupremeAI-quota-guard",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
            payload = json.load(resp)
        return bool(payload.get("private"))
    except Exception as exc:  # noqa: BLE001 — যাচাই-ব্যর্থতা আসল হিসাব আটকাবে না
        print(f"[quota-guard] repo visibility check failed ({exc}); billing path চলবে", file=sys.stderr)
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description="SupremeAI Actions quota guard (#68)")
    ap.add_argument("--year", type=int, default=_dt.datetime.now(_dt.timezone.utc).year)
    ap.add_argument(
        "--month", type=int, default=_dt.datetime.now(_dt.timezone.utc).month
    )
    ap.add_argument(
        "--threshold", type=float, default=0.8, help="alert ratio (default 0.8 = 80%%)"
    )
    args = ap.parse_args()

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if not token:
        print(
            "❌ [quota-guard] GH_TOKEN/GITHUB_TOKEN missing in env — fail-closed.",
            file=sys.stderr,
        )
        return 1

    # #1502 ফিক্স ৪: public repo-তে Actions minutes মিটার নয় — হিসাবই অপ্রযোজ্য।
    is_private = _repo_is_private(token, REPO)
    if is_private is False:
        verdict = {
            "applicable": False,
            "repo": REPO,
            "reason": "public repo — GitHub-hosted Actions minutes metered নয় (free/unlimited)",
            "note": "concurrency ও Render free-minutes সীমা আলাদা guard-এ",
        }
        print("[quota-guard] N/A: public repo — Actions minutes metered নয়", file=sys.stderr)
        print(json.dumps(verdict, indent=2))
        return 0

    url = f"https://api.github.com/organizations/{ORG_ID}/settings/billing/usage?year={args.year}&month={args.month}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "SupremeAI-quota-guard",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
        payload = json.load(resp)

    minutes = sum(
        float(u.get("quantity", 0.0))
        for u in payload.get("usageItems", [])
        if u.get("product") == "actions" and u.get("unitType") == "Minutes"
    )
    ratio = minutes / PLAN_MONTHLY_LIMIT
    alert = ratio >= args.threshold
    verdict = {
        "month": f"{args.year}-{args.month:02d}",
        "minutes_used": round(minutes, 1),
        "plan_limit": PLAN_MONTHLY_LIMIT,
        "ratio": round(ratio, 4),
        "threshold": args.threshold,
        "alert": alert,
    }
    print(
        f"[quota-guard] {verdict['month']}: {verdict['minutes_used']}/{int(PLAN_MONTHLY_LIMIT)} min "
        f"({verdict['ratio'] * 100:.1f}%) — {'⚠️ ALERT' if alert else 'ok'}",
        file=sys.stderr,
    )
    print(json.dumps(verdict, indent=2))
    return 1 if alert else 0


if __name__ == "__main__":
    sys.exit(main())
