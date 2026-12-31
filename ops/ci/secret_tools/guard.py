#!/usr/bin/env python3
"""একত্রিত secrets guard ইঞ্জিন (#1092)।

এই ফাইলে এখন দুটো স্বাধীন অংশ আছে, উভয়েই পুরনো আলাদা স্ক্রিপ্ট থেকে এসেছে:

1. নামকরণ-গার্ড (secret_naming_guard.py থেকে, ফেজ ১) — canonical (alias) নাম ব্যবহার
   রিপোর্ট করে; exit 0 always (report-only); --strict হলে fail। এই মডিউল সরাসরি চালালে
   (`python guard.py --check`) শুধু এই অংশই চলে — ops-maintenance.yml-এর কল ও pytest
   harness-এর CLI চুক্তি অক্ষত রাখতে main()/argparse ইচ্ছাকৃতভাবে অপরিবর্তিত।
2. প্রয়োজনীয়তা-চেক (check_required_secrets.py + check_frontend_secrets.py থেকে, ফেজ ২) —
   শুধু ফাংশন হিসেবে এক্সপোর্ট করা (run_required_secrets_check, run_frontend_secrets_check);
   এই ফাইলের নিজস্ব CLI dispatch এগুলো কল করে না, বরং ops/ci/check_frontend_secrets.py
   শিম সরাসরি import করে ব্যবহার করে (check_required_secrets শিম #1915-এ হার্ড-কাট —
   কল-সাইটরা সরাসরি এখানকার ফাংশনে চলে এসেছে)। দুটো ভিন্ন
   merge-গোষ্ঠীর CLI argv-parsing এক জায়গায় মিশিয়ে কোনোটারই বিদ্যমান চুক্তি ভাঙার ঝুঁকি
   নেওয়া হয়নি।

পুরনো পাথগুলো (secret_naming_guard.py, check_frontend_secrets.py) CLI-সামঞ্জস্য শিম —
bridge লেন ফাইল ডিলিট সমর্থন করে না (Issue #1340), তাই এটাই "সরানো"র সমতুল্য।
check_required_secrets.py শিম পরে #1915-এ হার্ড-কাট হয়েছে।
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys

try:
    import _repo_bootstrap  # noqa: F401  — repo-root import path SSOT (direct-run lane)
except ModuleNotFoundError:  # package-import lane: ops/ci এখনো sys.path-এ নেই
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
    import _repo_bootstrap  # noqa: F401

from ops.ci.secret_tools._common import (  # noqa: E402
    DEFAULT_REGISTRY as REGISTRY,
    build_alias_map,
    load_canonical_registry as load_registry,
)

__all__ = [
    "REGISTRY",
    "build_alias_map",
    "load_registry",
    "scan",
    "self_test",
    "main",
    "run_required_secrets_check",
    "run_frontend_secrets_check",
]


def scan(alias_map):
    """Return list of (file, line, alias, canonical) for alias usage in tracked-ish files."""
    findings = []
    roots = [".github", "core", "gateway", "scripts", "studio", "browser", "vscode", "infrastructure"]
    skip = {"node_modules", ".git", "__pycache__", "dist", "build", ".next", "target", "venv", ".venv"}
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, files in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip]
            for fn in files:
                if not fn.endswith((".py", ".ts", ".tsx", ".js", ".jsx", ".yml", ".yaml", ".env", ".sh")):
                    continue
                p = os.path.join(dirpath, fn)
                if os.path.getsize(p) > 500000:
                    continue
                try:
                    lines = open(p, encoding="utf-8", errors="replace").read().splitlines()
                except Exception:  # nosec B112 - deliberate try/except-continue skip of unreadable/irrelevant item
                    continue
                for i, line in enumerate(lines, 1):
                    for alias, canon in alias_map.items():
                        if re.search(r"\b" + re.escape(alias) + r"\b", line):
                            findings.append((p, i, alias, canon))
    return findings


def self_test():
    reg = {"families": {"X": {"canonical": {"CANON": ["ALIAS1"]}}}}
    amap = build_alias_map(reg)
    assert amap == {"ALIAS1": "CANON"}, amap  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("self-test: PASS (1/1)")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    # বাংলা মন্তব্য (#1092 ফেজ ১-অনুসারে sibling চুক্তি): nightly-offload (supremeai-public)
    # `secret_naming_guard.py --check --json > out.json` আকারে ডাকে — mirror_drift/
    # secret_hygiene/secret_graph_regen-এর মতোই মানুষের রিপোর্ট stderr-এ, JSON stdout-এ।
    ap.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = ap.parse_args()
    dest = sys.stderr if args.json else sys.stdout
    if args.self_test:
        ctx = contextlib.redirect_stdout(sys.stderr) if args.json else contextlib.nullcontext()
        with ctx:
            rc = self_test()
        if args.json:
            print(json.dumps({"self_test_ok": rc == 0}, ensure_ascii=False))
        return rc
    if not args.check:
        ap.print_help(file=dest)
        if args.json:
            print(json.dumps({"mode": "help", "hint": "run with --check for the report"}, ensure_ascii=False))
        return 0

    reg = load_registry()
    amap = build_alias_map(reg)
    findings = scan(amap)

    from collections import Counter
    c = Counter(f[2] for f in findings)
    print(f"== alias usage: {len(findings)} occurrence(s) across {len(c)} alias(es)", file=dest)
    for alias, canon in sorted(amap.items()):
        n = c.get(alias, 0)
        if n:
            print(f"   {alias} -> {canon}: {n} occurrence(s)", file=dest)
    shown = 0
    for p, i, alias, canon in findings:
        if shown < 15:
            print(f"      {p}:{i}", file=dest)
            shown += 1
    if len(findings) > shown:
        print(f"      ... and {len(findings)-shown} more", file=dest)

    if args.json:
        print(json.dumps({"ok": not (args.strict and findings), "strict": args.strict,
                          "alias_occurrences": len(findings), "distinct_aliases": len(c),
                          "sample": [f"{p}:{i}" for p, i, _a, _c in findings[:15]]}, ensure_ascii=False, indent=2))
    if args.strict and findings:
        print(f"FAIL (strict): {len(findings)} alias occurrence(s)", file=dest)
        return 1
    print("OK (report-only)" if not args.strict else "OK", file=dest)
    return 0


# ---------------------------------------------------------------------------
# প্রয়োজনীয়তা-চেক (#1092 ফেজ ২) — পুরনো শিমগুলো থেকে পোর্ট করা ফাংশন। এই ফাইলের
# CLI dispatch (উপরের main()) এগুলো কল করে না; বরং check_frontend_secrets.py শিম
# সরাসরি এই ফাংশনগুলো import করে (check_required_secrets শিম #1915-এ অপসারিত)।
# ---------------------------------------------------------------------------

from pathlib import Path as _Path

_REPO_ROOT = _Path(__file__).resolve().parents[3]


def run_required_secrets_check(argv):
    """বাংলা: পুরনো check_required_secrets শিম-এর হুবহু পোর্ট — phase অনুযায়ী critical/warning env-key যাচাই।"""
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    phase = argv[0] if argv else "pre_check"

    if phase == "pre_check":
        critical_keys = [
            "INFISICAL_CLIENT_ID",
            "INFISICAL_CLIENT_SECRET",
            "INFISICAL_PROJECT_ID",
            "RENDER_API_KEY",
            "CLOUDFLARE_API_TOKEN",
            "CLOUDFLARE_ACCOUNT_ID",
            "FIREBASE_PROJECT_ID",
            "GCP_SA_KEY",
        ]
        warning_keys = ["RENDER_PRIMARY_SVC_ID"]
    elif phase == "post_check_backend":
        critical_keys = ["RENDER_API_KEY"]
        warning_keys = [
            "RENDER_PRIMARY_SVC_ID",
            "RENDER_WORKER_SVC_ID",
            "RENDER_SCRAPER_SVC_ID",
        ]
    elif phase == "post_check_cloudflare":
        critical_keys = ["CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"]
        warning_keys = []
    else:
        print(f"Unknown phase: {phase}")
        return 1

    has_critical_failure = False

    print(f"\n🔍 Running secret validation for phase: {phase}...")

    for key in critical_keys:
        val = os.environ.get(key, "").strip()
        if not val:
            print(f"🚨 CRITICAL MISSING: {key} is required but missing or empty!")
            has_critical_failure = True
        else:
            print(f"✅ Found: {key}")

    for key in warning_keys:
        val = os.environ.get(key, "").strip()
        if not val:
            print(f"⚠️ WARNING MISSING: {key} is missing. Some non-critical features may fail.")
        else:
            print(f"✅ Found: {key}")

    if has_critical_failure:
        print("\n❌ Job failed due to missing CRITICAL secrets.")
        return 1
    print(f"\n✅ All critical secrets for {phase} are present.")
    return 0


_FRONTEND_BANNED_WORDS = ["SECRET", "PRIVATE", "PASSWORD", "SERVICE_KEY", "ADMIN_KEY", "STRIPE_SK"]
_FRONTEND_ALLOWED_VARS = ["VITE_FIREBASE_API_KEY", "VITE_SUPABASE_ANON_KEY"]
_VITE_PATTERN = re.compile(r"VITE_[A-Z0-9_]+")


def run_frontend_secrets_check(repo_root=None):
    """বাংলা: check_frontend_secrets.py-র পোর্ট।

    FIX (#1092 এর সময় আবিষ্কৃত): এই রিপোতে আর `frontend/` ডিরেক্টরি নেই — আসল ফ্রন্টএন্ড
    আলাদা `supremeai-public` রিপোতে সরে গেছে (frontend/package.json লাইভ 404 যাচাইকৃত)।
    আগে `os.walk()` একটা non-existent পাথে চুপচাপ কিছুই yield করত না, ফলে স্ক্রিপ্টটা
    প্রতিবার "✅ PASS: কোনো leakage নেই" বলত — অথচ আসলে শূন্যটা ফাইল স্ক্যান করত। এখন
    ডিরেক্টরি অনুপস্থিত থাকলে স্পষ্ট ::warning:: দেখিয়ে এটা জানানো হয় যে চেকটা আসলে কিছু
    যাচাই করেনি (exit code তবুও 0 — এটা এই রিপোর real architecture, ব্যর্থতা নয়)।
    """
    root = repo_root or _REPO_ROOT
    frontend_dir = root / "frontend"

    print("=== Scanning Frontend for Secret Leakage in VITE_ Variables ===")

    if not frontend_dir.is_dir():
        print(
            f"::warning::Frontend directory not found at {frontend_dir} -- this check is a "
            "no-op here. Frontend code now lives in the separate supremeai-public repo; run "
            "the equivalent check there if you need real VITE_ leak coverage."
        )
        return 0

    leaked_vars = set()

    for dirpath, _dirnames, filenames in os.walk(frontend_dir):
        if "node_modules" in dirpath or "dist" in dirpath:
            continue
        for filename in filenames:
            if not filename.endswith((".ts", ".tsx", ".html", ".js", ".jsx", ".json")):
                continue
            path = _Path(dirpath) / filename
            try:
                content_text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                print(f"::error::Unable to read frontend file {path}: {exc}")
                return 2
            for match in _VITE_PATTERN.findall(content_text):
                if match in _FRONTEND_ALLOWED_VARS:
                    continue
                if any(word in match for word in _FRONTEND_BANNED_WORDS):
                    leaked_vars.add((match, str(path.relative_to(frontend_dir))))

    if leaked_vars:
        print("::error::[Frontend Secret Leakage] Found VITE_ variables containing restricted words:")
        for var, rel_path in leaked_vars:
            print(f"  - {var} in {rel_path}")
        print("VITE_ variables are public. Do not store private keys or passwords in them.")
        return 1

    print("✅ PASS: No VITE_ secret leakage detected in frontend codebase.")
    return 0



if __name__ == "__main__":
    sys.exit(main())
