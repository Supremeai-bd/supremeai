#!/usr/bin/env python3
"""সিক্রেট রেজিস্ট্রি-বিল্ডার ইঞ্জিন (#1092 — build_secret_registry.py থেকে এসেছে)।

audit + vault-reconcile ডেটা থেকে scripts/ci/env_registry.json ম্যানিফেস্ট বানায়।
alias-mapping এখন _common.build_alias_map থেকে (dup বন্ধ)। পুরনো পাথ
(scripts/ci/build_secret_registry.py) CLI-সামঞ্জস্য shim — roster/test অক্ষত।

বাংলা (#2197 follow-up): audit ইনপুট (scratchpad/) রিপোতে নেই, তাই আগে `--check` সবসময় skip করত আর
ফাইল মুছলে registry-তে মৃত path জমত (৪৭টি)। এখন audit না থাকলেও `--check` যাচাই করে প্রতিটি `files`
path আছে কিনা; `--prune-missing` শুধু মুছে যাওয়া path বাদ দেয় ও `file_count` মেলায়। `refs` audit-সময়ের
snapshot সংখ্যা (তালিকাভুক্ত ফাইলের লাইন-গণনা নয়) — হিসাব অজানা, তাই বানানো হয় না, অপরিবর্তিত থাকে।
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
           "is_fake", "build_registry", "stale_paths", "prune_missing", "write_registry", "main"]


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


def stale_paths(registry, root: Path = Path(".")) -> list[str]:
    """`KEY: path` — registry-তে তালিকাভুক্ত কিন্তু ট্রিতে আর নেই এমন ফাইল।"""
    return [f"{k}: {f}" for k, meta in sorted(registry.items()) if isinstance(meta, dict)
            for f in meta.get("files") or [] if not (root / f).exists()]


def prune_missing(registry, root: Path = Path(".")) -> int:
    """মুছে যাওয়া path বাদ দেয় (in place) ও file_count মেলায়; বাদ পড়া path-এর সংখ্যা ফেরত দেয়।"""
    removed = 0
    for meta in registry.values():
        if not isinstance(meta, dict) or "files" not in meta:
            continue
        kept = [f for f in meta["files"] if (root / f).exists()]
        removed += len(meta["files"]) - len(kept)
        meta["files"], meta["file_count"] = kept, len(kept)
    return removed


def write_registry(registry, out: str = OUT) -> None:
    # বাংলা: commit-করা ফাইলের ফরম্যাট (indent=2 + শেষে newline) — অকারণ whole-file diff নয়।
    Path(out).write_text(json.dumps(registry, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="verify registry in sync with audit")
    parser.add_argument("--prune-missing", action="store_true",
                        help="drop listed files that no longer exist (refs snapshot kept)")
    args = parser.parse_args()

    if args.prune_missing:
        current = json.loads(Path(OUT).read_text(encoding="utf-8"))
        removed = prune_missing(current)
        write_registry(current)
        print(f"pruned {removed} missing path(s) -> {OUT}")
        return 0

    if not Path(AUDIT).exists():
        if args.check and Path(OUT).exists():
            stale = stale_paths(json.loads(Path(OUT).read_text(encoding="utf-8")))
            if stale:
                print(f"STALE: {len(stale)} registry path(s) no longer exist — run "
                      "`python scripts/ci/build_secret_registry.py --prune-missing`")
                print("\n".join("  " + line for line in stale[:20]))
                return 1
            print("OK: every registry path exists (audit file absent; full rebuild skipped)")
            return 0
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

    write_registry(registry)
    print("registry written: %d secrets -> %s" % (len(registry), OUT))
    print("in_vault:", sum(1 for v in registry.values() if v["in_vault"]))
    print("aliases:", sum(1 for v in registry.values() if v["is_alias"]))
    print("single-file:", sum(1 for v in registry.values() if v["file_count"] == 1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
