#!/usr/bin/env python3
"""mcp_boundary_guard — `infrastructure/mcp-control-plane` must not reach `core/` (Contract 5).

কী সমস্যা (Batch 3c, plan §9.4):

``.importlinter`` договরের বাকি ৪টা contract Python package-এর মধ্যে। কিন্তু
``infrastructure/mcp-control-plane`` একটা **আলাদা TypeScript package** — import-linter
ওটার ভেতর দেখতে পায় না (`Module 'infrastructure.mcp-control-plane.src' does not
exist`)। ফলে পুরো Contract 5 (mcp-control-plane → core নিষিদ্ধ) কেবল দলিলে ছিল,
কোনো গার্ডে ছিল না — অর্থাৎ decorative।

এই গার্ড সেটাই পূরণ করে: TypeScript-এর import/require/dynamic-import এবং tsconfig
path-alias, সবগুলো পথে ``core/``-এর দিকে তাকানো import খুঁজে বের করে।

নীতি:
  * **fail-closed boundary** — `core/`-এ যাওয়া যেকোনো পথ লঙ্ঘন, allowlist নেই।
  * মন্তব্য ও স্ট্রিং-লিটারাল বাদ দেওয়া হয়, নাহলে ডকুমেন্টেশনের উদাহরণই গার্ড ফেল করাত।
  * মিরর কপি (`public-mirror/**`) স্ক্যান করা হয় না — ওটা আলাদা রিপো ও আলাদা চুক্তি।

কখনো-ই করবে না: নেটওয়ার্ক, অটো-ফিক্স।

Usage:
    python scripts/ci/mcp_boundary_guard.py --check
    python scripts/ci/mcp_boundary_guard.py --self-test

Exit codes: 0 = boundary অটুট / self-test পাস · 1 = লঙ্ঘন · 2 = usage/IO ত্রুটি
"""
from __future__ import annotations

import argparse
import re
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_SRC = REPO_ROOT / "infrastructure" / "mcp-control-plane" / "src"

# TS/JS import forms we must see through. `import type` counts too: a type-only
# import still couples the two packages' build graphs.
_IMPORT_RE = re.compile(
    r"""(?:
        (?:^|[\s;])import\s+(?:type\s+)?(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]   # import x from '...'
      | (?:^|[\s;])export\s+(?:type\s+)?[^'"]*?\s+from\s+['"]([^'"]+)['"]        # export ... from '...'
      | \brequire\s*\(\s*['"]([^'"]+)['"]\s*\)                                    # require('...')
      | \bimport\s*\(\s*['"]([^'"]+)['"]\s*\)                                     # await import('...')
    )""",
    re.VERBOSE,
)
_LINE_COMMENT = re.compile(r"//[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)


def _strip_comments(text: str) -> str:
    """মন্তব্য সরান, কিন্তু স্ট্রিং-এর ভেতরের `//` (যেমন URL) অটুট থাকে।"""
    out: list[str] = []
    i, n = 0, len(text)
    quote: str | None = None
    while i < n:
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"`":
            quote = ch
            out.append(ch)
            i += 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j == -1 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j == -1 else j + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _specs(text: str) -> list[str]:
    found: list[str] = []
    for m in _IMPORT_RE.finditer(_strip_comments(text)):
        spec = next((g for g in m.groups() if g), None)
        if spec:
            found.append(spec)
    return found


def _targets_core(spec: str) -> bool:
    """এই import-spec কি `core/` ডিরেক্টরির দিকে তাক করছে?

    বাংলা: relative ও alias — দুই ফর্মই ধরা হয়। `../../core/x`, `@core/x`,
    `core/x`, `src/core/x` — সব। কিন্তু `@core-utils` বা `correlation` ভুল করে
    ধরা পড়বে না, কারণ segment-boundary মিলিয়ে দেখা হয়।
    """
    s = spec.strip()
    if s.startswith("@core/") or s == "@core":
        return True
    if s.startswith("core/"):
        return True
    segments = [seg for seg in s.replace("\\", "/").split("/") if seg not in ("", ".")]
    return "core" in segments


def scan(root: Path) -> list[tuple[str, int, str]]:
    """(relative path, line number, spec) — প্রতিটি `core/`-গামী speculative import।"""
    violations: list[tuple[str, int, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix not in (".ts", ".tsx", ".mts", ".js", ".mjs"):
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        cleaned = _strip_comments(raw)
        for spec in _specs(raw):
            if _targets_core(spec):
                # line number from the comment-stripped text so it stays honest
                idx = cleaned.find(spec)
                line = cleaned.count("\n", 0, idx) + 1 if idx >= 0 else 0
                violations.append((str(path.relative_to(root.parent)), line, spec))
    return violations


def _self_test() -> int:
    samples = {
        "ok_import.ts": "import { x } from './local/thing';\nimport fs from 'node:fs';\n",
        "ok_comment.ts": "// contract says: do not import from '../../core/x'\n/* neither from core/y */\nconst url = 'https://example.com/core/z';\n",
        "bad_relative.ts": "import { S } from '../../core/security/prompt_injection';\n",
        "bad_alias.ts": "import { b } from '@core/bus';\n",
        "bad_require.js": "const c = require('../../../core/config');\n",
        "bad_dynamic.ts": "const m = await import('core/models/agent');\n",
        "bad_export.ts": "export { T } from '../../core/types';\n",
        "ok_lookalike.ts": "import { u } from '@core-utils/helpers';\nimport { c } from './correlation';\n",
    }
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "src"
        root.mkdir()
        for name, body in samples.items():
            (root / name).write_text(body, encoding="utf-8")
        found = scan(root)
    bad = {Path(p).name for p, _, _ in found}
    expected = {"bad_relative.ts", "bad_alias.ts", "bad_require.js", "bad_dynamic.ts", "bad_export.ts"}
    if bad != expected:
        print(f"[mcp-boundary] SELF-TEST FAIL — expected {sorted(expected)}, got {sorted(bad)}")
        return 1
    print(f"[mcp-boundary] self-test OK — {len(expected)} violation forms caught, "
          f"{len(samples) - len(expected)} false positives avoided")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="mcp-control-plane must not import core/ (Contract 5)")
    ap.add_argument("--check", action="store_true", help="real tree lint")
    ap.add_argument("--self-test", action="store_true", help="prove the detector can fire")
    args = ap.parse_args(argv)

    if args.self_test:
        return _self_test()
    if not args.check:
        ap.print_usage()
        return 2
    if not MCP_SRC.is_dir():
        print(f"[mcp-boundary] SKIPPED — {MCP_SRC} not present in this checkout", file=sys.stderr)
        return 0

    violations = scan(MCP_SRC)
    scanned = sum(1 for p in MCP_SRC.rglob("*") if p.is_file() and p.suffix in (".ts", ".tsx", ".mts", ".js", ".mjs"))
    if violations:
        print(f"[mcp-boundary] FAIL — {len(violations)} import(s) reach core/ "
              f"(Contract 5; .importlinter cannot see this package):", file=sys.stderr)
        for path, line, spec in violations:
            print(f"  {path}:{line}  ->  {spec}", file=sys.stderr)
        return 1
    print(f"[mcp-boundary] OK — {scanned} file(s) scanned, 0 import(s) reach core/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
