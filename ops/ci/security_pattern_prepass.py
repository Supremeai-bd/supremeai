#!/usr/bin/env python3
"""Changed-file security pattern pre-pass (Issue #996 P0.2) — sure-hits only.

বাংলা মন্তব্য: CodeQL গভীর কিন্তু দেরিতে; এই pre-pass কেবল **নিশ্চিত-ভুল** প্যাটার্ন
(sure-hit) ধরে push/PR-এর সেকেন্ডেই — সন্দেহজনক কিন্তু অনিশ্চিত কিছু এখানে রিপোর্ট
হয় না (false-positive-safe: ছোট তালিকা, প্রতিটির কারণ নথিভুক্ত)। কোনো মিল না
পেলে exit 0; `--self-test` রোস্টার/হুক wiring-এর জন্য।

Sure-hit তালিকা (প্রতিটি ইচ্ছাকৃত ব্যবহারও প্রায় সবসময় বাগ):
  * অসমাপ্ত `</script>` inline-স্ট্রিং এর ভেতরে (Bad HTML filtering regexp পরিবার)
  * ডাবল-ইউনেস্কেপ `decodeURIComponent(decodeURIComponent(`

ব্যবহার:
    python scripts/ci/security_pattern_prepass.py --files a.ts b.js
    python scripts/ci/security_pattern_prepass.py --self-test
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

#: (নাম, compiled regex, কেন sure-hit) — নতুন প্যাটার্ন যোগ করলে কারণও লিখতে হবে।
SURE_HIT_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "unescaped-script-closer",
        re.compile(r"<\s*/\s*script[^a-zA-Z]", re.IGNORECASE),
        "an unescaped '</script' inside a JS/TS string or template breaks out of the script context (CWE-79 class); escape it as '<\\/script' or build it from parts",
    ),
    (
        "double-unescape",
        re.compile(r"decodeURIComponent\s*\(\s*decodeURIComponent\s*\("),
        "double-decoding mangles already-decoded input and enables smuggling (WAF bypass class); decode exactly once at the trust boundary",
    ),
]

SCAN_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".html"}
MAX_FILE_BYTES = 512_000


def scan_file(path: Path) -> list[tuple[str, int]]:
    """এক ফাইলের sure-hit মিল (নাম, লাইন) — পড়া না গেলে/এক্সটেনশন-বহির্ভূত হলে খালি (সৎ skip)।"""
    if path.suffix.lower() not in SCAN_EXTENSIONS:
        return []
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return []
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    hits: list[tuple[str, int]] = []
    for name, pattern, _why in SURE_HIT_PATTERNS:
        for match in pattern.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            hits.append((name, line))
    return hits


def self_test() -> int:
    """বাংলা: প্যাটার্ন-মেকানিক্সের নিজ-পরীক্ষা — কোনো রিপো-ফাইল ছোঁয় না।"""
    good = Path("/dev/null")  # খালি ফাইল → 0 মিল আশা
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".ts", delete=False) as fh:
        fh.write("const s = '<\\/script>'; // escaped — safe\nconst n = decodeURIComponent(x);\n")
        safe_path = Path(fh.name)
    with tempfile.NamedTemporaryFile("w", suffix=".ts", delete=False) as fh:
        fh.write("el.innerHTML = '<script>alert(1)</script>';\nconst v = decodeURIComponent(decodeURIComponent(q));\n")
        bad_path = Path(fh.name)
    try:
        assert scan_file(good) == []  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert scan_file(safe_path) == [], "escaped closer must not match"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        bad_hits = scan_file(bad_path)
        names = {name for name, _ in bad_hits}
        assert names == {"unescaped-script-closer", "double-unescape"}, bad_hits  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        print("[security-prepass] self-test PASS (2 sure-hits detected, safe file clean)")
        return 0
    except AssertionError as exc:
        print(f"[security-prepass] self-test FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        safe_path.unlink(missing_ok=True)
        bad_path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", nargs="*", default=[], help="changed files to scan")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    targets = [
        Path(f)
        for f in args.files
        if Path(f).exists()
    ]
    failures = 0
    for path in targets:
        for name, line in scan_file(path):
            failures += 1
            print(
                f"::error file={path},line={line}::security pre-pass sure-hit '{name}' — "
                f"fix before push (see the pattern's documented reason)"
            )
    if failures:
        print(
            f"[security-prepass] FAILED: {failures} sure-hit(s) in {len(targets)} scanned file(s); "
            "borderline cases belong to CodeQL, not here.",
            file=sys.stderr,
        )
        return 1
    print(f"[security-prepass] PASS ({len(targets)} changed JS/TS file(s) scanned, 0 sure-hits)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
