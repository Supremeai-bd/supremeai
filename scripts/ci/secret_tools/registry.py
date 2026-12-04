#!/usr/bin/env python3
"""সিক্রেট রেজিস্ট্রি-বিল্ডার ইঞ্জিন (#1092 — build_secret_registry.py থেকে এসেছে)।

audit + vault-reconcile ডেটা থেকে scripts/ci/env_registry.json ম্যানিফেস্ট বানায়।
alias-mapping এখন _common.build_alias_map থেকে (dup বন্ধ)। পুরনো পাথ
(scripts/ci/build_secret_registry.py) CLI-সামঞ্জস্য shim — roster/test অক্ষত।
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    import _repo_bootstrap  # noqa: F401  — repo-root import path SSOT (direct-run lane)
except ModuleNotFoundError:  # package-import lane
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
    import _repo_bootstrap  # noqa: F401

from scripts.ci.secret_tools._common import (  # noqa: E402
    DEFAULT_REGISTRY as CANON,
    build_alias_map,
    is_fake,
    parse_audit_entries,
)

AUDIT = "scratchpad/audit_keys_output.txt"
RECONCILE = "scratchpad/vault_reconcile.json"
OUT = "scripts/ci/env_registry.json"

__all__ = ["AUDIT", "RECONCILE", "CANON", "OUT", "parse_audit", "load_canonical_aliases",
           "is_fake", "build_registry", "main"]


def parse_audit(path):
    """পুরনো চুক্তি-রূপ: {key: {"refs", "files"}} — কোর পার্স _common-এ।"""
    return parse_audit_entries(path)


def load_canonical_aliases():
    """পুরনো চুক্তি: CANON পাথ থেকে {alias: canonical}।"""
    return build_alias_map(json.loads(Path(CANON).read_text(encoding="utf-8"))) if Path(CANON).exists() else {}


def build_registry():
    audit = parse_audit(AUDIT)
    reconcile = json.load(open(RECONCILE, encoding="utf-8")) if Path(RECONCILE).exists() else {}
    vault_keys = set(reconcile.get("vault", []))
    amap = load_canonical_aliases()
    registry = {}
    for k, d in audit.items():
        files = sorted(set(d["files"]))
        registry[k] = {
            "refs": d["refs"],
            "file_count": len(files),
            "files": files,
            "in_vault": k in vault_keys,
            "is_placeholder_or_test": is_fake(k),
            "canonical": amap.get(k, k),
            "is_alias": k in amap,
        }
    return registry


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="verify registry in sync with audit")
    args = parser.parse_args()

    if not Path(AUDIT).exists():
        print("audit file missing; skipping")
        return 0

    registry = build_registry()

    if args.check:
        if not Path(OUT).exists():
            print("registry file missing")
            return 1
        cur = json.load(open(OUT, encoding="utf-8"))
        if cur == registry:
            print("OK: registry in sync (%d secrets)" % len(registry))
            return 0
        print("DRIFT: registry out of sync with audit")
        print("  committed: %d secrets" % len(cur))
        print("  rebuilt:   %d secrets" % len(registry))
        return 1

    json.dump(registry, open(OUT, "w", encoding="utf-8"), indent=1, sort_keys=True)
    print("registry written: %d secrets -> %s" % (len(registry), OUT))
    print("in_vault:", sum(1 for v in registry.values() if v["in_vault"]))
    print("aliases:", sum(1 for v in registry.values() if v["is_alias"]))
    print("single-file:", sum(1 for v in registry.values() if v["file_count"] == 1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
