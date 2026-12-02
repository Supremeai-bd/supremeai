#!/usr/bin/env python3
"""সিক্রেট নামকরণ-গার্ড ইঞ্জিন (#1092 — secret_naming_guard.py থেকে এসেছে)।

canonical (alias) নাম ব্যবহার রিপোর্ট করে; exit 0 always (report-only);
--strict হলে alias-ব্যবহার পেলে fail। পুরনো পাথ (scripts/ci/secret_naming_guard.py)
CLI-সামঞ্জস্য shim — ops-maintenance.yml-এর `--check` কল ও pytest harness অক্ষত।
"""
from __future__ import annotations

import argparse
import os
import re
import sys

try:
    import _repo_bootstrap  # noqa: F401  — repo-root import path SSOT (direct-run lane)
except ModuleNotFoundError:  # package-import lane: scripts/ci এখনো sys.path-এ নেই
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
    import _repo_bootstrap  # noqa: F401

from scripts.ci.secrets._common import (  # noqa: E402
    DEFAULT_REGISTRY as REGISTRY,
    build_alias_map,
    load_canonical_registry as load_registry,
)

__all__ = ["REGISTRY", "build_alias_map", "load_registry", "scan", "self_test", "main"]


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
                except Exception:
                    continue
                for i, line in enumerate(lines, 1):
                    for alias, canon in alias_map.items():
                        if re.search(r"\b" + re.escape(alias) + r"\b", line):
                            findings.append((p, i, alias, canon))
    return findings


def self_test():
    reg = {"families": {"X": {"canonical": {"CANON": ["ALIAS1"]}}}}
    amap = build_alias_map(reg)
    assert amap == {"ALIAS1": "CANON"}, amap
    print("self-test: PASS (1/1)")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.check:
        ap.print_help()
        return 0

    reg = load_registry()
    amap = build_alias_map(reg)
    findings = scan(amap)

    from collections import Counter
    c = Counter(f[2] for f in findings)
    print(f"== alias usage: {len(findings)} occurrence(s) across {len(c)} alias(es)")
    for alias, canon in sorted(amap.items()):
        n = c.get(alias, 0)
        if n:
            print(f"   {alias} -> {canon}: {n} occurrence(s)")
    shown = 0
    for p, i, alias, canon in findings:
        if shown < 15:
            print(f"      {p}:{i}")
            shown += 1
    if len(findings) > shown:
        print(f"      ... and {len(findings)-shown} more")

    if args.strict and findings:
        print(f"FAIL (strict): {len(findings)} alias occurrence(s)")
        return 1
    print("OK (report-only)" if not args.strict else "OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
