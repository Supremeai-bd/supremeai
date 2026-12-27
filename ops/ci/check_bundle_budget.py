#!/usr/bin/env python3
"""Web bundle budget gate (audit §8): dist JS/total size বাজেটের ওপরে গেলে exit 1।

CI-তে build-এর পর চালানো যায়; বাজেট `config/bundle-budget.json`-এ।
dist না থাকলে exit 2 (build আগে করো)।

ব্যবহার: python3 ops/ci/check_bundle_budget.py [--dist public-mirror/dist] [--budget config/bundle-budget.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def measure(dist: Path) -> dict[str, int]:
    js_bytes = total = 0
    for f in dist.rglob("*"):
        if not f.is_file():
            continue
        size = f.stat().st_size
        total += size
        if f.suffix == ".js":
            js_bytes += size
    return {"js_bytes": js_bytes, "total_bytes": total, "files": sum(1 for f in dist.rglob("*") if f.is_file())}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dist", default="public-mirror/dist")
    ap.add_argument("--budget", default="config/bundle-budget.json")
    args = ap.parse_args(argv)
    dist = Path(args.dist)
    if not dist.is_dir():
        print(f"check_bundle_budget: {dist} নেই — আগে web build করো।", file=sys.stderr)
        return 2
    budget = json.loads(Path(args.budget).read_text(encoding="utf-8"))
    got = measure(dist)
    over = []
    if got["js_bytes"] > int(budget.get("max_js_bytes", 0)):
        over.append(f"JS {got['js_bytes']} > budget {budget['max_js_bytes']}")
    if got["total_bytes"] > int(budget.get("max_total_bytes", 0)):
        over.append(f"total {got['total_bytes']} > budget {budget['max_total_bytes']}")
    print(f"bundle: {got} | budget: {budget}")
    if over:
        print("BUDGET EXCEEDED: " + "; ".join(over), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
