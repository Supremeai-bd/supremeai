#!/usr/bin/env python3
"""Catalog metadata overlay (C4 হালকা সংস্করণ) — প্রতি tool-এর version/test-status।

কেন: agent_catalog কোন script আছে তা বলে, কিন্তু কোনটার version আছে,
কোনটা test দিয়ে ঢাকা — তা নেই। এই overlay `ops/ci/*.py` স্ক্যান করে
প্রতি script-এর metadata (version, purpose, main আছে কিনা, test coverage)
এক machine-readable ফাইলে (`docs/generated/tool_metadata.json`) দেয় —
agent_catalog-এর সঙ্গে path মিলিয়ে compose করা যায়। আলাদা Hub
registry নয়: বিদ্যমান catalog-এর ওপর হালকা metadata স্তর।

Test coverage সংজ্ঞা: `tests/ci/test_<stem>.py` বা `tests/test_<stem>.py`
আছে, অথবা কোনো test ফাইলের বিষয়বস্তুতে `<stem>.py` উল্লেখ আছে।

Modes: default summary · --write · --check (drift হলে exit 1) · --json
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT_JSON = ROOT / "docs/generated/tool_metadata.json"
OUT_REL = "docs/generated/tool_metadata.json"
_VERSION_RE = re.compile(r"""^__version__\s*=\s*["']([^"']+)["']""", re.M)
_VERSION2_RE = re.compile(r"""^VERSION\s*=\s*["']([^"']+)["']""", re.M)


def _purpose_and_main(path: Path) -> tuple[str, bool]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, OSError):
        return "", False
    doc = ast.get_docstring(tree) or ""
    first = doc.splitlines()[0].strip() if doc.splitlines() else ""
    has_main = any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and n.name == "main" and n.col_offset == 0 for n in tree.body)
    return first[:200], has_main


def _version_of(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = _VERSION_RE.search(text) or _VERSION2_RE.search(text)
    return m.group(1) if m else None


def build_metadata(root: Path) -> dict[str, Any]:
    ops_dir = root / "ops/ci"
    entries: list[dict[str, Any]] = []
    test_files: list[Path] = []
    for base in (root / "tests/ci", root / "tests"):
        if base.is_dir():
            test_files += sorted(base.glob("test_*.py"))
    texts: dict[Path, str] = {}
    for tf in test_files:
        try:
            texts[tf] = tf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            texts[tf] = ""
    scripts = sorted(ops_dir.glob("*.py")) if ops_dir.is_dir() else []
    for script in scripts:
        stem = script.stem
        rel = script.relative_to(root).as_posix()
        purpose, has_main = _purpose_and_main(script)
        covered_by: list[str] = []
        for cand in (root / "tests/ci" / f"test_{stem}.py", root / "tests" / f"test_{stem}.py"):
            if cand.exists():
                covered_by.append(cand.relative_to(root).as_posix())
        for tf, text in texts.items():
            if f"{stem}.py" in text:
                rel_tf = tf.relative_to(root).as_posix()
                if rel_tf not in covered_by:
                    covered_by.append(rel_tf)
        entries.append({
            "path": rel,
            "purpose": purpose,
            "version": _version_of(script),
            "has_main": has_main,
            "test_status": "covered" if covered_by else "no-test",
            "covered_by": covered_by,
        })
    return {
        "generatedBy": "ops/ci/catalog_metadata.py",
        "counts": {
            "scripts": len(entries),
            "versioned": sum(e["version"] is not None for e in entries),
            "tested": sum(e["test_status"] == "covered" for e in entries),
            "with_main": sum(e["has_main"] for e in entries),
        },
        "tools": entries,
    }


def _drift(committed: dict[str, Any], current: dict[str, Any]) -> bool:
    committed = {k: v for k, v in committed.items() if k != "generatedAt"}
    return committed != current


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT), help="repo root (default: parents[2])")
    parser.add_argument("--write", action="store_true", help=f"{OUT_REL} লেখো")
    parser.add_argument("--check", action="store_true", help="committed metadata-এর সঙ্গে তুলনা")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args(argv)
    root = Path(args.root)
    out_json = root / OUT_REL

    def say(*a, **k):
        print(*a, file=sys.stderr if args.json else sys.stdout, **k)

    metadata = build_metadata(root)

    if args.check:
        if not out_json.exists():
            say(f"metadata missing — run with --write first")
            return 1
        committed = json.loads(out_json.read_text(encoding="utf-8"))
        drift = _drift(committed, metadata)
        if args.json:
            print(json.dumps({"drift": drift, "counts": metadata["counts"]},
                             ensure_ascii=False, indent=2))
        else:
            say("DRIFT: tool metadata stale — regenerate with --write" if drift
                else "OK: tool metadata up to date")
        return 1 if drift else 0

    if args.write:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        payload = {"generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **metadata}
        out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                            encoding="utf-8")
        say(f"wrote {OUT_REL}")

    if args.json:
        print(json.dumps(metadata, ensure_ascii=False, indent=2))
    else:
        c = metadata["counts"]
        say(f"scripts={c['scripts']} versioned={c['versioned']} tested={c['tested']} with_main={c['with_main']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
