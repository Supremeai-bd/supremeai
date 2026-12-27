#!/usr/bin/env python3
"""Provider API-key health check (audit §4/§17): dead key আগেভাগে ধরা।

Dry-run (default): কোন env var আছে/নেই তালিকা করে, network ছোঁয় না।
--run: পরিচিত provider-দের models endpoint-এ হালকা GET দিয়ে classify করে
(valid / auth_fail 401·403 / quota 429 / suspended / network_error)।
কোনো key-value লগ হয় না — শুধু নাম + status। Nightly smoke থেকে ডাকা যায়।

ব্যবহার: python3 ops/ci/provider_key_health.py [--run] [--env-names A,B,C]
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable

PROBES: dict[str, str] = {
    "OPENROUTER_API_KEY": "https://openrouter.ai/api/v1/models",
    "GEMINI_API_KEY": "https://generativelanguage.googleapis.com/v1beta/models",
    "GOOGLE_API_KEY": "https://generativelanguage.googleapis.com/v1beta/models",
    "COHERE_API_KEY": "https://api.cohere.com/v1/models",
    "MISTRAL_API_KEY": "https://api.mistral.ai/v1/models",
    "GROQ_API_KEY": "https://api.groq.com/openai/v1/models",
}
DEFAULT_ENV_NAMES = list(PROBES) + ["KILO_API_KEY", "CEREBRAS_API_KEY"]


def classify(status_code: int, body: str = "") -> str:
    if status_code == 200:
        return "valid"
    if status_code in (401, 403):
        return "suspended" if "SUSPENDED" in body.upper() else "auth_fail"
    if status_code == 429:
        return "quota"
    return f"http_{status_code}"


def urllib_fetch(url: str) -> tuple[int, str]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 - fixed provider URLs
            return resp.status, resp.read().decode("utf-8", errors="ignore")[:2000]
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="ignore")[:2000]
    except Exception as exc:  # network_error — নাম ছাড়া বিস্তারিত নয়
        return 0, type(exc).__name__


def probe_envs(names: list[str], env: dict[str, str],
               fetch: Callable[[str], tuple[int, str]]) -> dict[str, Any]:
    report: dict[str, Any] = {}
    for name in names:
        present = bool((env.get(name) or "").strip())
        if not present:
            report[name] = "missing"
        elif name in PROBES:
            code, body = fetch(PROBES[name])
            report[name] = "network_error" if code == 0 else classify(code, body)
        else:
            report[name] = "present_unprobed"
    return report


def main(argv: list[str] | None = None, fetch: Callable[[str], tuple[int, str]] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", action="store_true", help="আসল probe চালাও (network); default dry-run")
    ap.add_argument("--env-names", default="", help="comma-separated env var নাম (default পরিচিত তালিকা)")
    args = ap.parse_args(argv)
    names = [n.strip() for n in args.env_names.split(",") if n.strip()] or DEFAULT_ENV_NAMES
    if not args.run:
        present = [n for n in names if (os.environ.get(n) or "").strip()]
        print(f"[dry-run] names={len(names)} present={present}")
        print("আসল probe: --run (key-value কখনো print হয় না)")
        return 0
    report = probe_envs(names, dict(os.environ), fetch or urllib_fetch)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    bad = {k: v for k, v in report.items() if v in ("auth_fail", "suspended")}
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
