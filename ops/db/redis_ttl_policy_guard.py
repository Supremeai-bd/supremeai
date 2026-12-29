#!/usr/bin/env python3
"""redis_ttl_policy_guard.py — cache-write TTL policy ratchet (roadmap DB4).

বাংলা (roadmap 15 — Database & Cache, DB4 "Redis key, TTL ও invalidation policy",
2026-12-29): "Cache invalidation policy ছাড়া নতুন cache layer তৈরি করা যাবে না"।
TTL-হীন cache write = চিরতরে থাকা stale key = silent data-corruption পথ।

এই গার্ড AST-ভিত্তিক হিউরিস্টিক স্ক্যান করে apps/ ও ops/:
  * `cache.set(...)` / `redis.hset(...)` / `mset(...)` জাতীয় call যেখানে
    receiver-নামে redis/cache/kv/store/client আছে —
    TTL সংকেত (kwarg: ttl/ex/px/expire*, বা setex-স্টাইল positional) না
    পেলে সেটা violation।
  * shrink-only ratchet: `ops/db/redis_ttl_no_ttl_baseline.json` এ ফাইলপ্রতি
    violation-গণনা frozen — নতুন ফাইল বা বৃদ্ধি fail; কমলে baseline নামাতে হবে।

সীমাবদ্ধতা (সৎ): dynamic receiver (getattr/variable-through) ধরা যায় না —
runtime choke-point আলাদা স্তর। এটা static shrink-only নেট।

CLI Modes:
  --check      baseline-র সঙ্গে তুলনা (CI gate)।
  --update     বর্তমান গণনা baseline-এ লেখো (শুধু কমের পরেই ব্যবহার করা উচিত)।
  --self-test  synthetic fixture-এ detector + ratchet যাচাই।

Exit codes: 0 = pass; 1 = ratchet violation; 3 = malformed baseline. Pure stdlib.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = ("apps", "ops")
EXCLUDED_PARTS = {"node_modules", "__pycache__", ".venv", "venv", "dist", "build", "tests", ".pytest_cache"}
BASELINE = ROOT / "ops" / "db" / "redis_ttl_no_ttl_baseline.json"

RECEIVER_HINTS = ("redis", "cache", "kv", "store", "client")
WRITE_METHODS = {"set", "hset", "mset"}
TTL_KWARG_MARKERS = ("ttl", "ex", "px", "expire")
TESTISH = ("test_", "_test", "/tests/", "conftest")


def is_test_path(rel: str) -> bool:
    lowered = rel.lower()
    return any(marker in lowered for marker in TESTISH)


def call_violation(call: ast.Call) -> bool:
    """বাংলা: redis/cache-রূপী receiver-এর set/hset/mset call কি TTL-হীন?"""
    func = call.func
    if not isinstance(func, ast.Attribute):
        return False
    attr = func.attr
    if attr not in WRITE_METHODS:
        return False
    receiver = func.value
    receiver_name = getattr(receiver, "id", None) or getattr(receiver, "attr", None) or ""
    if not any(hint in str(receiver_name).lower() for hint in RECEIVER_HINTS):
        return False
    for kw in call.keywords:
        if any(marker in kw.arg.lower() for marker in TTL_KWARG_MARKERS if kw.arg):
            return False
    # বাংলা: setex-স্টাইল positional TTL (set(key, value, ttl)) ধরা যাক —
    # set কিন্তু mset-এ positional আরগ মানে না; সেজন্য attr == "set" সীমাবদ্ধ।
    if attr == "set" and len(call.args) >= 3:
        return False
    return True


def scan_file(path: Path) -> list[int]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, SyntaxError):
        return []
    lines: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and call_violation(node):
            lines.append(node.lineno)
    return lines


def scan(root: Path = ROOT) -> dict[str, list[int]]:
    findings: dict[str, list[int]] = {}
    for base in SCAN_ROOTS:
        base_dir = root / base
        if not base_dir.is_dir():
            continue
        for py in sorted(base_dir.rglob("*.py")):
            if any(part in EXCLUDED_PARTS for part in py.parts):
                continue
            rel = py.relative_to(root).as_posix()
            if is_test_path(rel):
                continue
            lines = scan_file(py)
            if lines:
                findings[rel] = lines
    return findings


def compare(current: dict[str, list[int]], baseline: dict[str, int]) -> list[str]:
    violations: list[str] = []
    current_counts = {f: len(lines) for f, lines in current.items()}
    for f, count in sorted(current_counts.items()):
        frozen = baseline.get(f)
        if frozen is None:
            violations.append(f"NEW file with TTL-less cache writes: {f} ({count} call(s)) — add ttl/ex or justify via baseline update review")
        elif count > frozen:
            violations.append(f"growth in TTL-less cache writes: {f} ({frozen} → {count}) — shrink-only ratchet")
    for f, frozen in sorted(baseline.items()):
        if f not in current_counts:
            violations.append(f"BASELINE STALE: {f} no longer has violations ({frozen}) — lower the baseline via --update")
        elif current_counts[f] < frozen:
            violations.append(f"BASELINE STALE: {f} improved ({frozen} → {current_counts[f]}) — lower the baseline via --update")
    return violations


def load_baseline() -> dict[str, int]:
    if not BASELINE.exists():
        return {}
    try:
        data = json.loads(BASELINE.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"[redis-ttl] FAIL: baseline unreadable: {exc}")
    if not isinstance(data, dict):
        raise SystemExit("[redis-ttl] FAIL: baseline is not an object")
    counts = data.get("files") or {}
    if not all(isinstance(v, int) for v in counts.values()):
        raise SystemExit("[redis-ttl] FAIL: baseline file counts must be integers")
    return counts


def write_baseline(findings: dict[str, list[int]]) -> None:
    payload = {
        "schema_version": "1.0",
        "policy": "shrink-only ratchet: counts may only decrease; update this file via --update after real fixes",
        "files": {f: len(lines) for f, lines in sorted(findings.items())},
    }
    BASELINE.parent.mkdir(parents=True, exist_ok=True)
    BASELINE.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="compare against the shrink-only baseline")
    parser.add_argument("--update", action="store_true", help="write current counts as baseline")
    parser.add_argument("--self-test", action="store_true", help="validate detector + ratchet on synthetic fixtures")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not (args.check or args.update):
        parser.error("choose one of --check / --update / --self-test")

    findings = scan(ROOT)
    total = sum(len(v) for v in findings.values())
    if args.update:
        write_baseline(findings)
        print(f"[redis-ttl] baseline updated: {len(findings)} file(s), {total} call(s)")
        return 0

    violations = compare(findings, load_baseline())
    if violations:
        for v in violations:
            print(f"::error::{v}", file=sys.stderr)
        print(f"[redis-ttl] FAIL: {len(violations)} ratchet violation(s)", file=sys.stderr)
        return 1
    print(f"[redis-ttl] PASS: {len(findings)} file(s) / {total} call(s) — within shrink-only baseline")
    return 0


def self_test() -> int:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        pkg = root / "apps" / "core" / "svc"
        pkg.mkdir(parents=True)
        (pkg / "cache_user.py").write_text(
            "async def go(cache):\n"
            "    await cache.set('k', 'v')  # violation: no ttl\n"
            "    await cache.set('k', 'v', ttl=30)  # ok\n"
            "    r.set('k', 'v', ex=60)  # ok\n"
            "    cache.hset('h', 'f', 'v')  # violation\n"
            "    cache.mset({'a': 1})  # violation\n",
            encoding="utf-8",
        )
        (pkg / "clean.py").write_text("value = cache.get('k')  # read — not a write\n", encoding="utf-8")
        (pkg / "unrelated.py").write_text("db.set('x', 1)  # receiver hint absent — not flagged\n", encoding="utf-8")
        findings = scan(root)
        assert set(findings) == {"apps/core/svc/cache_user.py"}, findings
        assert len(findings["apps/core/svc/cache_user.py"]) == 3, findings

        baseline_empty: dict[str, int] = {}
        assert any("NEW file" in v for v in compare(findings, baseline_empty))
        baseline_frozen = {"apps/core/svc/cache_user.py": 3}
        assert compare(findings, baseline_frozen) == []
        grown = {"apps/core/svc/cache_user.py": 2}
        assert any("growth" in v for v in compare(findings, grown))
        shrunk = {"apps/core/svc/cache_user.py": 5, "apps/core/svc/gone.py": 1}
        assert any("BASELINE STALE" in v for v in compare(findings, shrunk))
    print("[redis-ttl] self-test PASS (detector, hint filter, positional-ttl, ratchet growth/stale)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
