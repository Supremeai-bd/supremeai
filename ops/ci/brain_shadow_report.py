#!/usr/bin/env python3
"""Tiny Brain PR-triage shadow agreement report (P3 evidence tool).

বাংলা (2026-12-26): pr_review_shadow সারি থেকে প্রতি model_version-এর
agreement/abstain/tier পরিসংখ্যান — P3 gated flip-এর সিদ্ধান্তের প্রমাণ।
শুধু পড়ে, কিছু লেখে না। SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY লাগে
(brain service-এর record_shadow-এর একই env contract)।

Usage:
  SUPABASE_URL=... SUPABASE_SERVICE_ROLE_KEY=... \
    python ops/ci/brain_shadow_report.py [--limit 1000]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from typing import Any


def fetch_shadow_rows(limit: int = 1000) -> list[dict[str, Any]]:
    url = (os.environ.get("SUPABASE_URL") or "").strip().rstrip("/")
    key = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise SystemExit("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY আবশ্যক (shadow report-এর জন্য)")
    endpoint = f"{url}/rest/v1/pr_review_shadow?select=*&order=created_at.desc&limit={int(limit)}"
    req = urllib.request.Request(endpoint, headers={
        "apikey": key, "Authorization": f"Bearer {key}", "User-Agent": "brain-shadow-report"})
    with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - owner-configured Supabase URL
        rows = json.loads(resp.read().decode("utf-8"))
    return rows if isinstance(rows, list) else []


CONF_BINS = ((0, 55), (55, 70), (70, 85), (85, 101))


def _conf_bin(confidence: Any) -> str | None:
    if not isinstance(confidence, (int, float)):
        return None
    for lo, hi in CONF_BINS:
        if lo <= confidence < hi:
            return f"{lo}-{hi - 1}"
    return None


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure aggregation — প্রতি model_version + overall agreement।

    বাংলা (v13): clear-precision (tier=clear হলে panel সত্যিই MERGE বলত কিনা —
    panel-skip সিদ্ধান্তের আসল মেট্রিক) + confidence-bin calibration (bin-wise
    agree rate; confidence বিশ্বাসযোগ্য কিনা দেখায়) যোগ।
    """
    by_model: dict[str, dict[str, Any]] = {}
    disagreements: list[dict[str, Any]] = []
    for row in rows:
        version = row.get("model_version") or "unknown"
        bucket = by_model.setdefault(version, {
            "n": 0, "labeled": 0, "agree": 0, "abstain": 0,
            "tier_counts": {}, "brain_counts": {}, "panel_counts": {},
            "clear_labeled": 0, "clear_agree": 0,
            "conf_bins": {f"{lo}-{hi - 1}": {"n": 0, "agree": 0} for lo, hi in CONF_BINS},
        })
        bucket["n"] += 1
        if row.get("brain_abstain"):
            bucket["abstain"] += 1
        tier = row.get("brain_tier") or "?"
        bucket["tier_counts"][tier] = bucket["tier_counts"].get(tier, 0) + 1
        brain_rec = row.get("brain_recommendation") or "?"
        bucket["brain_counts"][brain_rec] = bucket["brain_counts"].get(brain_rec, 0) + 1
        panel_rec = row.get("panel_recommendation")
        if panel_rec:
            bucket["labeled"] += 1
            bucket["panel_counts"][panel_rec] = bucket["panel_counts"].get(panel_rec, 0) + 1
            if tier == "clear":
                bucket["clear_labeled"] += 1
                if panel_rec == "MERGE":
                    bucket["clear_agree"] += 1
            bin_name = _conf_bin(row.get("brain_confidence"))
            if bin_name is not None:
                bucket["conf_bins"][bin_name]["n"] += 1
                if row.get("agree"):
                    bucket["conf_bins"][bin_name]["agree"] += 1
            if row.get("agree"):
                bucket["agree"] += 1
            elif row.get("agree") is False and len(disagreements) < 10:
                disagreements.append({"repo": row.get("repo"), "pr_number": row.get("pr_number"),
                                      "brain": brain_rec, "panel": panel_rec,
                                      "model_version": version})
    for bucket in by_model.values():
        labeled = bucket["labeled"]
        bucket["agreement_rate"] = round(bucket["agree"] / labeled, 4) if labeled else None
        bucket["abstain_rate"] = round(bucket["abstain"] / bucket["n"], 4) if bucket["n"] else None
        bucket["clear_precision"] = (round(bucket["clear_agree"] / bucket["clear_labeled"], 4)
                                     if bucket["clear_labeled"] else None)
        bucket["calibration_bins"] = [
            {"range": name, "n_labeled": b["n"],
             "agree_rate": round(b["agree"] / b["n"], 4) if b["n"] else None}
            for name, b in bucket.pop("conf_bins").items()
        ]
    total_labeled = sum(b["labeled"] for b in by_model.values())
    total_agree = sum(b["agree"] for b in by_model.values())
    return {
        "total_rows": len(rows),
        "labeled_rows": total_labeled,
        "overall_agreement_rate": round(total_agree / total_labeled, 4) if total_labeled else None,
        "by_model": dict(sorted(by_model.items())),
        "disagreements_sample": disagreements,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--json", action="store_true",
                    help="uniform agent contract (output is always JSON; error-ও JSON)")
    args = ap.parse_args(argv)
    try:
        summary = summarize(fetch_shadow_rows(args.limit))
    except SystemExit as exc:
        if not args.json:
            raise
        print(f"brain_shadow_report: {exc}", file=sys.stderr)
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
