#!/usr/bin/env python3
"""PR Tier-2 battery কে N shard-এ ভাগ করে — প্রতিটি টেস্ট-ফাইল ঠিক এক shard-এ।

বাংলা: config/ci/pr-battery.args-এর সব pytest flag (`-` দিয়ে শুরু) প্রতি shard-এ থাকে;
টেস্ট-ফাইলের পথগুলো ফাইলের আকারের ভিত্তিতে (সবচেয়ে ভারী আগে, সবচেয়ে হালকা shard-এ)
deterministic ভাবে ভাগ হয়। কোনো ফাইল হারায় না, দ্বিগুণও হয় না।
"""

from __future__ import annotations

import argparse
from pathlib import Path


def load_entries(config: Path) -> tuple[list[str], list[str]]:
    flags: list[str] = []
    tests: list[str] = []
    for raw in config.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        (flags if line.startswith("-") else tests).append(line)
    return flags, tests


def partition(tests: list[str], shards: int, root: Path) -> list[list[str]]:
    if shards < 1:
        raise ValueError("shards must be >= 1")
    weight = {t: _weight(root / t) for t in tests}
    buckets: list[list[str]] = [[] for _ in range(shards)]
    loads = [0] * shards
    # LPT: ভারী ফাইল আগে, সবচেয়ে হালকা bucket-এ; tie-break নাম দিয়ে → deterministic।
    for test in sorted(tests, key=lambda t: (-weight[t], t)):
        idx = min(range(shards), key=lambda i: (loads[i], i))
        buckets[idx].append(test)
        loads[idx] += weight[test]
    return [sorted(b) for b in buckets]


def _weight(path: Path) -> int:
    try:
        return max(1, path.stat().st_size)
    except OSError:
        return 1  # অনুপস্থিত ফাইল: pytest নিজেই error দেবে; এখানে ভার ১ ধরি


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--shards", type=int, required=True)
    parser.add_argument("--index", type=int, required=True, help="1-based shard index")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    if not 1 <= args.index <= args.shards:
        parser.error("--index must be within 1..--shards")
    flags, tests = load_entries(args.config)
    buckets = partition(tests, args.shards, args.root)
    chosen = buckets[args.index - 1]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(flags + chosen) + "\n", encoding="utf-8")
    print(f"shard {args.index}/{args.shards}: {len(chosen)} test paths -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
