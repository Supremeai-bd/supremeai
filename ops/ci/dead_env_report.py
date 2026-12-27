#!/usr/bin/env python3
"""Dead `.env.example` surface report — measured purge-প্রস্তুতি (report-only)।

বাংলা (adoption Part 6): `.env.example`-এ হাজারের বেশি key-name থাকলে কোনগুলো
আসলেই কোডে ব্যবহৃত হয় তা gut-feeling দিয়ে বলা যায় না। এই script এক পাসে
codebase-এর সব env-like token তুলে তিন ভাগে ভাগ করে:

- `used` — production code/config-এ reference আছে;
- `test_or_docs_only` — শুধু test/doc/CI-script-এ reference (prod consumer নেই);
- `unused_everywhere` — কোথাও reference নেই (purge candidate)।

এটি **শুধু report** — কিছু delete/modify করে না। Purge সিদ্ধান্ত মানুষের;
এই রিপোর্ট দিয়ে পরিমাপযোগ্য তালিকা পাওয়া যায় (যেমন FIRECRAWL_API_KEY:
CI audit script ব্যবহার করে, prod consumer নেই → `test_or_docs_only`-এ পড়বে)।

Usage:
    python ops/ci/dead_env_report.py [--root .] [--env-file .env.example] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_KEY_LINE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
_TOKEN = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9_]{2,})(?![A-Za-z0-9_])")
_SCAN_SUFFIXES = {".py", ".yml", ".yaml", ".sh", ".toml", ".cfg", ".ini", ".js", ".ts"}
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache",
              ".pytest_cache", ".ruff_cache", "dist", "build", ".next", "public-mirror"}
_MAX_FILE_BYTES = 2 * 1024 * 1024


def parse_env_keys(text: str) -> list[str]:
    """`.env.example` text থেকে key নামের তালিকা (ক্রম বজায় রেখে, dup বাদে)।"""
    keys: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        match = _KEY_LINE.match(line.strip())
        if match and match.group(1) not in seen:
            seen.add(match.group(1))
            keys.append(match.group(1))
    return keys


def _is_test_or_docs(path: Path) -> bool:
    parts = {p.lower() for p in path.parts}
    name = path.name.lower()
    return (
        "tests" in parts or "test" in parts or name.startswith("test_")
        or name.endswith("_test.py") or path.suffix == ".md" or "docs" in parts
    )


def referenced_tokens(text: str) -> set[str]:
    """একটা text-এ থাকা সব env-like token (বড়হাতের, ≥3 অক্ষর)।"""
    return set(_TOKEN.findall(text))


def scan_references(root: Path) -> tuple[set[str], set[str]]:
    """(prod_references, anywhere_references) — এক পাস, bounded।"""
    prod: set[str] = set()
    anywhere: set[str] = set()
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in _SCAN_SUFFIXES:
            continue
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        try:
            if path.stat().st_size > _MAX_FILE_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        tokens = referenced_tokens(text)
        anywhere |= tokens
        if not _is_test_or_docs(path.relative_to(root)):
            prod |= tokens
    return prod, anywhere


def classify_keys(keys: list[str], prod_refs: set[str], anywhere_refs: set[str]) -> dict[str, list[str]]:
    report: dict[str, list[str]] = {"used": [], "test_or_docs_only": [], "unused_everywhere": []}
    for key in keys:
        if key in prod_refs:
            report["used"].append(key)
        elif key in anywhere_refs:
            report["test_or_docs_only"].append(key)
        else:
            report["unused_everywhere"].append(key)
    return report


def build_report(root: Path, env_file: Path) -> dict[str, object]:
    keys = parse_env_keys(env_file.read_text(encoding="utf-8", errors="ignore"))
    prod_refs, anywhere_refs = scan_references(root)
    report = classify_keys(keys, prod_refs, anywhere_refs)
    return {
        "env_file": str(env_file),
        "total_keys": len(keys),
        "used": len(report["used"]),
        "test_or_docs_only": len(report["test_or_docs_only"]),
        "unused_everywhere": len(report["unused_everywhere"]),
        "categories": report,
    }


def _self_test() -> int:
    """Synthetic-tree smoke (run_all_guards roster): classification-এর তিন ভাগই
    ঠিকমতো আলাদা হলে 0, নাহলে 1 — offline, deterministic."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "app").mkdir()
        (root / "app" / "prod.py").write_text('import os\nVAL = os.getenv("USED_FLAG")\n', encoding="utf-8")
        (root / "tests").mkdir()
        (root / "tests" / "test_x.py").write_text('os.getenv("TEST_ONLY_FLAG")\n', encoding="utf-8")
        (root / ".env.example").write_text("# c\nUSED_FLAG=\nTEST_ONLY_FLAG=demo\nDEAD_FLAG=\n", encoding="utf-8")
        report = build_report(root, root / ".env.example")
    cats = report["categories"]  # type: ignore[assignment]
    ok = (
        report["total_keys"] == 3
        and "USED_FLAG" in cats["used"]  # type: ignore[index]
        and "TEST_ONLY_FLAG" in cats["test_or_docs_only"]  # type: ignore[index]
        and "DEAD_FLAG" in cats["unused_everywhere"]  # type: ignore[index]
    )
    print("dead_env_report self-test:", "OK" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".", help="repo root to scan")
    parser.add_argument("--env-file", default=".env.example", help="env example file")
    parser.add_argument("--json", action="store_true", help="machine-readable full output")
    parser.add_argument("--limit", type=int, default=50, help="print cap per category (text mode)")
    parser.add_argument("--self-test", action="store_true", help="run built-in smoke checks and exit")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    root = Path(args.root)
    env_file = Path(args.env_file)
    if not env_file.is_absolute():
        env_file = root / env_file
    report = build_report(root, env_file)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(f"env keys: {report['total_keys']} | used: {report['used']} | "
          f"test/docs-only: {report['test_or_docs_only']} | unused: {report['unused_everywhere']}")
    categories = report["categories"]  # type: ignore[assignment]
    for name in ("unused_everywhere", "test_or_docs_only"):
        items = categories[name]  # type: ignore[index]
        print(f"\n== {name} ({len(items)}, showing {min(len(items), args.limit)}) ==")
        for key in items[: args.limit]:
            print(f"  {key}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
