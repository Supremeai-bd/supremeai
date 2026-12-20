#!/usr/bin/env python3
"""import_namespace_guard — কোডের কোথায় কোন নামে মডিউল আমদানি হয়, তার একক মানচিত্র।

বাংলা (অডিট ২০২৬-১২-০৯, P1-৫): এই রেপোতে একই ফাইল **তিন নামে** আমদানি হয় —
`core.X` (৪,৬৪৪ বার), `X` (৫৫১ বার, `core/` sys.path-এ থাকলে), আর `backend.X`
(কিছু পুরনো স্ক্রিপ্টে)। `core/api/__init__.py`-এর `_TwinNamespaceFinder` শুধু
**প্যাকেজের** (`apps.core.api` ↔ `api`) twin বানায় — প্যাকেজের *ভিতরের মডিউল*
(`apps.core.database.supabase_client` ↔ `database.supabase_client`) twin হয় না।
ফলে `database.*` নামে করা import যদি `core/` sys.path-এ না-থাকে, তাহলে
`ModuleNotFoundError` — আর যেহেতু ১৮৭টি try-ব্লক সেটি `except Exception`-এ
গিলে ফেলে (জলাতঙ্ক), ফল হয় **নীরব** উপসর্গ: সুপাবেজ অডিট-লগ বিচ্ছিন্ন,
`database.*`-এর monkeypatch নীরব-অকার্যকর ইত্যাদি। `core/` sys.path-এ থাকলে
আবার একই ফাইল দুই নামে দুইবার execute হয় → ভিন্ন class object → `isinstance`
ব্যর্থ।

এই গার্ড প্যাটার্ন নিষিদ্ধ করে না (সেটা হাজারো লাইনের রিফ্যাক্টর, এখনই নয়) —
বরং **নতুন** ধাক্কা ও **নতুন** নীরবতা আটকায় এবং মোট সংখ্যা বেসলাইন-থেকে কমায়:

1. `config/ci/import_namespaces_baseline.json` — প্রতি (ফাইল, সিবলিং-নাম)
   জোড়ার বর্তমান সংখ্যা। বেশি হলে **FAIL** (নতুন ধাক্কা), কম হলে জানায়
   (বেসলাইন নামানো দরকার)।
2. একই try-ব্লকে সিবলিং short-name import + `except Exception` (বা বিনা-টাইপ
   `except`) = নীরব import-ব্যর্থতা → বেসলাইনে বেঁধে রাখা, নতুন হলে **FAIL**।
3. `backend.X`-এর মতো মৃত প্রিফিক্স থাকলে জানায় (মাইগ্রেশন-অবশিষ্ট)।

সৎ সীমা: গার্ড রানটাইমে `import` ঘটায় না — শুধু AST পড়ে। তাই "এই import
আসলে পাওয়া যায় কি না" তা এখানে যাচাই হয় না; সেটি চালায়
`tests/test_import_contract_guard.py` (import-linter) আর বাস্তব টেস্ট-স্যুট।

ব্যবহার:
    python3 scripts/ci/import_namespace_guard.py --check      # CI: বেসলাইন মেনে
    python3 scripts/ci/import_namespace_guard.py --update     # বেসলাইন নতুন করে লেখা

Exit: 0 = বেসলাইনের মধ্যে; 1 = রিগ্রেশন; 2 = বেসলাইন নেই/পড়া যায়নি।
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "config" / "ci" / "import_namespaces_baseline.json"

# `core/`-এর ভিতরের top-level প্যাকেজ-নাম: এগুলো short-name-এ আমদানি হলে
# `core/` sys.path-এ থাকা লাগে, নইলে ModuleNotFoundError (এবং try/except-এ নীরব)।
SIBLINGS = frozenset(
    {
        "adaptive_engine",
        "admin",
        "agents",
        "api",
        "brain",
        "database",
        "memory",
        "middleware",
        "models",
        "monitoring",
        "security",
        "self_evolution",
        "services",
        "tools",
        "utils",
    }
)

# মৃত/পুরনো প্রিফিক্স — `backend/` ডিরেক্টরি আর নেই, তাই এগুলো কেবল ব্যর্থ হতে পারে।
DEAD_PREFIXES = frozenset({"backend"})

SWALLOWING = frozenset(
    {"Exception", "BaseException", "ImportError", "ModuleNotFoundError"}
)


def _iter_files() -> list[Path]:
    """রেপোর ভিতরের সব .py — tests সহ, virtualenv ও generated tree বাদে।"""
    skip = {"node_modules", "__pycache__", "build", "dist", ".git"}
    out = []
    for path in ROOT.rglob("*.py"):
        parts = set(path.relative_to(ROOT).parts)
        if parts & skip or any(
            part in {".venv", "venv"} or part.startswith((".venv-", "venv-"))
            for part in parts
        ):
            continue
        out.append(path)
    return sorted(out)


def _short_name(node: ast.ImportFrom) -> str | None:
    """`from X.y import z` → X (relative import হলে None)।"""
    if node.level and node.level > 0:
        return None
    if not node.module:
        return None
    return node.module.split(".")[0]


def _handler_catches_anything(handler: ast.ExceptHandler) -> bool:
    """`except Exception` / `except ImportError` / bare `except` — নীরব-সক্ষম।"""
    if handler.type is None:
        return True
    names: list[str] = []
    if isinstance(handler.type, ast.Name):
        names = [handler.type.id]
    elif isinstance(handler.type, ast.Tuple):
        names = [e.id for e in handler.type.elts if isinstance(e, ast.Name)]
    return any(n in SWALLOWING for n in names)


def scan() -> tuple[dict[str, dict[str, int]], dict[str, int], list[str]]:
    """(per-file sibling counts, per-sibling totals, dead-prefix notes) ফেরত।"""
    per_file: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    totals: dict[str, int] = defaultdict(int)
    dead: list[str] = []

    for path in _iter_files():
        rel = path.relative_to(ROOT).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            name = _short_name(node)
            if name is None:
                continue
            if name in SIBLINGS:
                per_file[rel][name] += 1
                totals[name] += 1
            elif name in DEAD_PREFIXES:
                dead.append(f"{rel}:{node.lineno} from {node.module} ...")

    return (
        {f: dict(v) for f, v in per_file.items()},
        dict(totals),
        sorted(dead),
    )


def scan_swallowed() -> dict[str, int]:
    """নীরব-সক্ষম try-ব্লকে সিবলিং import — প্রতি ফাইলে সংখ্যা।

    বাংলা: শুধু *সংখ্যা* বেসলাইনে রাখা হয়, লাইন-নম্বর নয় — নাহলে প্রতিটি
    কোড-এডিটে বেসলাইন ভাঙত (গার্ড তখন শব্দ করে থামত, যা আসল রিগ্রেশনকে ঢেকে দিত)।
    """
    counts: dict[str, int] = defaultdict(int)
    for path in _iter_files():
        rel = path.relative_to(ROOT).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Try):
                continue
            if not any(_handler_catches_anything(h) for h in node.handlers):
                continue
            if any(
                isinstance(inner, ast.ImportFrom)
                and (_short_name(inner) or "") in SIBLINGS
                for inner in ast.walk(node)
            ):
                counts[rel] += 1
    return dict(counts)


def load_baseline() -> dict:
    if not BASELINE.is_file():
        raise FileNotFoundError(f"baseline missing: {BASELINE.relative_to(ROOT)}")
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def write_baseline(
    per_file: dict[str, dict[str, int]],
    totals: dict[str, int],
    swallowed: dict[str, int],
    dead: list[str],
) -> None:
    payload = {
        "_comment": (
            "অডিট ২০২৬-১২-০৯ (P1-৫) — short-name sibling imports ও নীরব try-ব্লকের "
            "বর্তমান সংখ্যা। বাড়লে scripts/ci/import_namespace_guard.py --check ব্যর্থ হয়; "
            "কমালে --update দিয়ে বেসলাইন নামাতে হয় (ratchet)।"
        ),
        "siblings": {k: totals[k] for k in sorted(totals)},
        "per_file": {f: dict(sorted(v.items())) for f, v in sorted(per_file.items())},
        "swallowed_by_file": dict(sorted(swallowed.items())),
        "dead_prefix_uses": dead,
    }
    BASELINE.parent.mkdir(parents=True, exist_ok=True)
    BASELINE.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def check() -> int:
    try:
        baseline = load_baseline()
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"FAIL(2): {exc}", file=sys.stderr)
        return 2

    per_file, totals, dead = scan()
    swallowed = scan_swallowed()
    failures: list[str] = []
    improvements: list[str] = []

    base_totals = baseline.get("siblings", {})
    for name, count in sorted(totals.items()):
        was = base_totals.get(name, 0)
        if count > was:
            failures.append(f"sibling '{name}': {was} → {count} (+{count - was})")
        elif count < was:
            improvements.append(f"sibling '{name}': {was} → {count}")

    base_files = baseline.get("per_file", {})
    for rel, names in sorted(per_file.items()):
        base_names = base_files.get(rel, {})
        for name, count in sorted(names.items()):
            was = base_names.get(name, 0)
            if count > was:
                failures.append(f"{rel}: '{name}' {was} → {count}")

    base_swallowed = baseline.get("swallowed_by_file", {})
    for rel, count in sorted(swallowed.items()):
        was = base_swallowed.get(rel, 0)
        if count > was:
            failures.append(
                f"{rel}: {was} → {count} try-block(s) swallow a sibling import "
                "(except Exception hides ModuleNotFoundError)"
            )

    for entry in dead:
        failures.append(
            f"dead prefix: {entry} (no such directory; import can only fail)"
        )

    if failures:
        print(f"FAIL: {len(failures)} import-namespace regression(s)", file=sys.stderr)
        for item in failures:
            print(f"  ✗ {item}", file=sys.stderr)
        print(
            "\nঠিক করার দুই পথ: (ক) `from core.X... import ...` লিখুন (একক নাম), "
            "নইলে (খ) সত্যিই দরকার হলে `--update` দিয়ে বেসলাইন বাড়ান — "
            "কিন্তু তাতে নীরব-ব্যর্থতার ঝুঁকিও বাড়ে, তাই PR-এ কারণ লিখুন।",
            file=sys.stderr,
        )
        return 1

    print(
        f"PASS: {len(per_file)} file(s), {sum(totals.values())} short-name sibling import(s) "
        f"across {len(totals)} name(s); {sum(swallowed.values())} swallowing try-block(s) "
        f"in {len(swallowed)} file(s) — all within baseline"
    )
    if improvements:
        print(
            f"note: {len(improvements)} count(s) dropped below baseline — run --update to ratchet down"
        )
        for item in improvements[:10]:
            print(f"  ↓ {item}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--check", action="store_true", help="compare against the committed baseline"
    )
    group.add_argument(
        "--update", action="store_true", help="rewrite the baseline from the tree"
    )
    group.add_argument(
        "--report", action="store_true", help="print the inventory, no verdict"
    )
    args = parser.parse_args(argv)

    per_file, totals, dead = scan()
    swallowed = scan_swallowed()

    if args.update:
        write_baseline(per_file, totals, swallowed, dead)
        print(f"baseline written: {BASELINE.relative_to(ROOT)}")
        return 0
    if args.report:
        print(f"{len(per_file)} file(s) import a sibling under its short name")
        for name, count in sorted(totals.items(), key=lambda kv: -kv[1]):
            print(f"  {name:16s} {count:5d}")
        print(
            f"{sum(swallowed.values())} swallowing try-block(s) in {len(swallowed)} file(s)"
        )
        for entry in dead:
            print(f"  dead: {entry}")
        return 0
    return check()


if __name__ == "__main__":
    sys.exit(main())
