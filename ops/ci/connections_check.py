#!/usr/bin/env python3
"""Connections board — প্রতি integration configured কিনা, এক নজরে।

FounderOS M10 (Connections) pattern: প্রতিটি টুল Connected / Not configured
দেখায়। এখানে নামমাত্র উপস্থিতি check: env var সেট আছে কিনা, file/ডিরেক্টরি
আছে কিনা — **মান কখনো পড়ে না, ছাপে না**; কোনো network call করে না।

Exit সবসময় 0 (diagnostic board, gate নয়) — missing মানে "Not configured" সারি,
যাতে owner এক পেজে দেখতে পায় কী সেট করা বাকি (যেমন MISTRAL_API_KEY)।

Usage: python3 ops/ci/connections_check.py [--json]
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

#: (env var, label, set-up hint) — শুধু ওগুলোই যেগুলো repo-র কোড সত্যিই পড়ে,
#: runner-সরবরাহকৃত var (GITHUB_* ইত্যাদি) বাদে।
ENV_CHECKS: list[tuple[str, str, str]] = [
    ("SUPABASE_URL", "Supabase project URL", "brain service / Tower env-এ সেট করুন"),
    ("SUPABASE_SERVICE_ROLE_KEY", "Supabase service role key",
     "Infisical থেকে secret_loader দিয়ে লোড করুন"),
    ("MISTRAL_API_KEY", "Mistral LLM key", "Infisical-এ যোগ করুন (owner)"),
    ("GH_TOKEN", "GitHub token (GH_TOKEN)", "CI/runner secret-এ সেট করুন"),
    ("GITHUB_TOKEN", "GitHub token (GITHUB_TOKEN)", "CI/runner secret-এ সেট করুন"),
    ("CLOUDFLARE_API_TOKEN", "Cloudflare API token",
     "active_slot_status-এর KV pointer পড়তে লাগে"),
    ("CLOUDFLARE_ACCOUNT_ID", "Cloudflare account id", "CLOUDFLARE_API_TOKEN-এর সঙ্গে সেট করুন"),
    ("RENDER_API_KEY", "Render API key", "deploy workflow secret-এ সেট করুন"),
    ("QDRANT_URL", "Qdrant URL", "vector/memory service env-এ সেট করুন"),
    ("QDRANT_API_KEY", "Qdrant API key", "QDRANT_URL-এর সঙ্গে সেট করুন"),
    ("INFISICAL_CLIENT_ID", "Infisical machine identity (id)", "secret_loader boot-এর জন্য"),
    ("INFISICAL_CLIENT_SECRET", "Infisical machine identity (secret)", "secret_loader boot-এর জন্য"),
]

#: (repo-relative path, label, set-up hint)
FILE_CHECKS: list[tuple[str, str, str]] = [
    ("config/service_registry.yaml", "Service registry (slot A/B URLs)",
     "config/service_registry.yaml তৈরি করুন"),
    ("docs/runbooks/manual_tools.yml", "Manual tools registry", "docs/runbooks/manual_tools.yml"),
    ("infra/supabase/migrations", "Supabase migrations directory",
     "infra/supabase/migrations — local-only migration থাকলে push করার সিদ্ধান্ত নিন"),
]


def build_board(environ: dict | None = None, root: Path = ROOT) -> dict:
    """উপস্থিতি-ভিত্তিক connections board (মান কখনো অন্তর্ভুক্ত নয়)।"""
    env = os.environ if environ is None else environ
    checks: list[dict] = []
    for name, label, hint in ENV_CHECKS:
        present = bool(str(env.get(name, "")).strip())
        checks.append({
            "target": name, "label": label, "kind": "env", "present": present,
            "status": "connected" if present else "not_configured",
            "hint": None if present else hint,
        })
    for rel, label, hint in FILE_CHECKS:
        present = (root / rel).exists()
        checks.append({
            "target": rel, "label": label, "kind": "file", "present": present,
            "status": "connected" if present else "not_configured",
            "hint": None if present else hint,
        })
    connected = sum(1 for c in checks if c["present"])
    return {
        "schema": 1,
        "checks": checks,
        "summary": {"total": len(checks), "connected": connected,
                    "not_configured": len(checks) - connected},
    }


def render_text(board: dict) -> list[str]:
    """board → মানুষের-পাঠ্য লাইন (Connected / NOT CONFIGURED)।"""
    lines = ["Connections board (উপস্থিতি-ভিত্তিক; কোনো মান দেখানো হয় না):"]
    for check in board["checks"]:
        if check["present"]:
            lines.append(f"  ✅ connected       {check['target']} ({check['kind']}) — {check['label']}")
        else:
            lines.append(f"  ❌ NOT CONFIGURED  {check['target']} ({check['kind']}) — {check['label']}")
            if check.get("hint"):
                lines.append(f"     → {check['hint']}")
    summary = board["summary"]
    lines.append(f"সারাংশ: connected={summary['connected']} not_configured={summary['not_configured']} "
                 f"total={summary['total']}")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = ap.parse_args(argv)
    board = build_board()
    if args.json:
        print(json.dumps(board, ensure_ascii=False, indent=2))
    else:
        for line in render_text(board):
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
