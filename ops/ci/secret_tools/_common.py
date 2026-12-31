#!/usr/bin/env python3
"""শেয়ার্ড সিক্রেট-টুলিং প্রিমিটিভ (#1092) — canonical registry / alias-map / audit parse।

বাংলা মন্তব্য: আগে একই লজিক অন্তত ৩ জায়গায় কপি ছিল — secret_naming_guard.py-র
build_alias_map, build_secret_registry.py-র load_canonical_aliases (তথা
secret_hygiene_guard.py-র parse_audit একই রেজেক্স-কোর)। এক-জায়গা চুক্তি:
থ্রেশহোল্ড/রেজেক্স ড্রিফট ঝুঁকি বন্ধ।
"""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

DEFAULT_REGISTRY = "ops/ci/canonical_name_registry.json"


def load_canonical_registry(path: str | Path | None = None) -> dict[str, Any]:
    """canonical_name_registry.json লোড (missing হলে হালকা {} — caller সিদ্ধান্ত)।"""
    p = Path(path or DEFAULT_REGISTRY)
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def build_alias_map(reg: dict[str, Any]) -> dict[str, str]:
    """{alias: canonical} — families.canonical.* থেকে (naming guard-এর মূল লজিক)।"""
    amap: dict[str, str] = {}
    for info in reg.get("families", {}).values():
        for canon, aliases in info.get("canonical", {}).items():
            for a in aliases:
                amap[a] = canon
    return amap


def load_alias_map(path: str | Path | None = None) -> dict[str, str]:
    """registry লোড + alias-map এক কলে (registry builder-এর পুরনো চুক্তি)।"""
    return build_alias_map(load_canonical_registry(path))


def parse_audit_entries(path: str | Path) -> dict[str, dict[str, Any]]:
    """audit_keys_output.txt কোর-পার্স — {key: {refs, files}} (builder-রূপ; ফাইল না থাকলে {})।"""
    data: dict[str, dict[str, Any]] = {}
    key = None
    if not path or not Path(path).exists():
        return data
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^([A-Z0-9_]+)\s+\(refs:\s*(\d+)\)\s*$", line.strip())
        if m:
            key = m.group(1)
            data[key] = {"refs": int(m.group(2)), "files": []}
            continue
        if key and line.strip().startswith("-"):
            fm = re.match(r"^-\s+(.+):\d+\s*$", line.strip())
            if fm:
                data[key]["files"].append(fm.group(1))
    return data


def is_fake(k: str) -> bool:
    """টেস্ট/প্লেসহোল্ডার নাম শনাক্ত (registry builder-এর চুক্তি)।"""
    return k.startswith(("TEST_", "MOCK_", "PLACEHOLDER_", "INVALID_", "MISSING_", "TOTALLY_UNKNOWN_",
                         "MY_SECRET", "STRONG_SECRET", "ASYNC_SECRET", "REDACTED_", "FATAL_SECRET",
                         "MODE_FATAL_", "HARDCODED_", "UNRELATED_VAULT_", "VAULT_SECRET", "VAULT_TOKEN"))


def parse_guard_cli(self_test_fn: Callable[[], int]) -> tuple[argparse.Namespace, Any, int | None]:
    """শেয়ার্ড guard CLI প্রিঅ্যাম্বল (--check/--strict/--self-test/--json) — DRY (#3158)।"""
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = ap.parse_args()
    dest = sys.stderr if args.json else sys.stdout
    if args.self_test:
        ctx = contextlib.redirect_stdout(sys.stderr) if args.json else contextlib.nullcontext()
        with ctx:
            rc = self_test_fn()
        if args.json:
            print(json.dumps({"self_test_ok": rc == 0}, ensure_ascii=False))
        return args, dest, rc
    if not args.check:
        ap.print_help(file=dest)
        if args.json:
            print(json.dumps({"mode": "help", "hint": "run with --check for the report"}, ensure_ascii=False))
        return args, dest, 0
    return args, dest, None
