#!/usr/bin/env python3
"""Wildcard-import ratchet guard (audit roadmap Phase 1.3, 2026-12-28).

বাংলা: audit roadmap-এর "Legacy dependency reduction" ধাপের স্থায়ী CI গেট।
`from X import *` namespace দূষিত করে এবং dependency visibility কমায় — তাই
নতুন wildcard import fail-close করে, আর পুরোনোগুলো shrink-only baseline-এ
র‍্যাচেট করে (architecture_gap_baseline.json-এর একই দর্শন: module মুক্তভাবে
বেরিয়ে যেতে পারে, ঢোকার জন্য deliberate commit লাগে)।

Scope: apps/ infra/ ops/ (runtime + tooling); tests ও public-mirror বাদ।
Line-anchored regex — string literal বা comment-এর "from x import *" ধরা হয় না।

Usage:
  python3 ops/ci/wildcard_import_guard.py --check            # CI gate (default)
  python3 ops/ci/wildcard_import_guard.py --update-baseline  # deliberate refresh
  python3 ops/ci/wildcard_import_guard.py --self-test        # synthetic proof
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = ROOT / "config" / "wildcard_import_baseline.json"

SCAN_ROOTS = ("apps", "infra", "ops")
EXCLUDED_PARTS = frozenset({"tests", "test", "node_modules", "public-mirror", ".git"})
# বাংলা: line-anchored — string-literal ("from x import *") আর docstring বাদ দিতে
# লাইনের শুরুতে whitespace + `from` লাগবেই। noqa-যুক্ত deliberate re-export-ও গোনা হয়।
WILDCARD_RE = re.compile(r"^\s*from\s+[\w.]+\s+import\s+\*")

GENERATOR_NOTE = "ops/ci/wildcard_import_guard.py"


def scan(dirs: tuple[str, ...] = SCAN_ROOTS, root: Path = ROOT) -> dict[str, int]:
    """বাংলা: scoped tree-র প্রতি-ফাইল wildcard-import গণনা (sorted dict)।"""
    counts: dict[str, int] = {}
    for top in dirs:
        base = root / top
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            rel = path.relative_to(root).as_posix()
            if any(part in EXCLUDED_PARTS for part in path.parts):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            hits = sum(1 for line in text.splitlines() if WILDCARD_RE.match(line))
            if hits:
                counts[rel] = counts.get(rel, 0) + hits
    return dict(sorted(counts.items()))


def evaluate(current: dict[str, int], baseline: dict[str, int]) -> list[str]:
    """বাংলা: shrink-only র‍্যাচেট — কমা মুক্ত, বাড়লে বা নতুন ফাইল হলে fail।"""
    problems: list[str] = []
    for file, count in sorted(current.items()):
        base = baseline.get(file)
        if base is None:
            problems.append(f"NEW wildcard-import file: {file} ({count})")
        elif count > base:
            problems.append(f"GROWTH in {file}: {base} -> {count}")
    return problems


def _self_test() -> int:
    """বাংলা: synthetic tree দিয়ে তিনটি আচরণ প্রমাণ — detect / growth / shrink-free।"""
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as td:
        tmp_root = Path(td)
        app = tmp_root / "apps" / "demo"
        app.mkdir(parents=True)
        (app / "bad.py").write_text('from x import *\nNOTE = "from y import * is fine in a string"\n', encoding="utf-8")
        (app / "clean.py").write_text("from x import y\n", encoding="utf-8")

        found = scan(("apps",), root=tmp_root)
        assert found == {"apps/demo/bad.py": 1}, found  # string literal গোনা হয়নি

        # Growth fail: baseline-এ 0 ছিল, এখন 1
        problems = evaluate(found, {"apps/demo/bad.py": 0})
        assert any("GROWTH" in p for p in problems), problems

        # নতুন ফাইল fail
        problems = evaluate(found, {})
        assert any("NEW wildcard-import file" in p for p in problems), problems

        # Shrink pass: baseline বেশি থাকলে সমস্যা নেই (modules may leave freely)
        problems = evaluate(found, {"apps/demo/bad.py": 5})
        assert problems == [], problems

        # বাদ দেওয়া: tests ফোল্ডার স্ক্যান হয় না
        test_dir = tmp_root / "apps" / "demo" / "tests"
        test_dir.mkdir()
        (test_dir / "t.py").write_text("from x import *\n", encoding="utf-8")
        found2 = scan(("apps",), root=tmp_root)
        assert found2 == {"apps/demo/bad.py": 1}, found2
    print("wildcard_import_guard self-test: PASS")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="CI gate: fail on new/grown wildcard imports")
    parser.add_argument("--update-baseline", action="store_true", help="deliberately (re)pin the baseline")
    parser.add_argument("--self-test", action="store_true", help="synthetic behaviour proof")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    current = scan()
    if args.update_baseline:
        payload = {
            "_comment": "Per-file wildcard-import floors (Phase 1.3 ratchet). Modules may LEAVE freely; growth needs a deliberate baseline refresh. Regenerate via ops/ci/wildcard_import_guard.py --update-baseline.",
            "generated_by": GENERATOR_NOTE,
            "modules": current,
        }
        BASELINE_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"baseline updated: {len(current)} files, {sum(current.values())} wildcard imports")
        return 0

    baseline_doc: dict = {}
    if BASELINE_PATH.is_file():
        baseline_doc = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    baseline = baseline_doc.get("modules", {})

    problems = evaluate(current, baseline)
    if problems:
        print(f"wildcard_import_guard: {len(problems)} problem(s)")
        for p in problems:
            print(f"  - {p}")
        print("fix: explicit imports লিখুন, অথবা deliberate refresh: --update-baseline")
        return 1
    print(f"wildcard_import_guard: PASS ({len(current)} known files, {sum(current.values())} imports, ratchet hold)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
