#!/usr/bin/env python3
"""Hardcoded-date test fixture guard (Issue #996 P0.3) — WARNING-ONLY.

বাংলা মন্তব্য: `*.test.*` ফিক্সচারে absolute timestamp (`'2026-11-28T10:00:00Z'`
জাতীয়) সময়ের সাথে বয়স বাড়ে — age-window লজিক ("২৪ ঘণ্টার বেশি পুরনো") যেসব
টেস্ট ব্যবহার করে সেগুলো কয়েক দিন পর অকারণে ভাঙে (লাইভ উদাহরণ:
AdminTaskQueueView.test.tsx)। এই গার্ড কেবল `::warning` দেয় + সমাধান সাজেস্ট
করে (`vi.useFakeTimers()` / `setSystemTime`) — কখনো ব্লক নয়, কারণ কিছু
absolute তারিখ বৈধ ফিক্সচারও। নয়ি প্রথমে noise মাপা হবে।

ব্যবহার:
    python scripts/ci/test_date_guard.py --files a.test.tsx b.test.py
    python scripts/ci/test_date_guard.py --self-test
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

#: ISO-8601 তারিখ/টাইমস্ট্যাম্প — কেবল ফিক্সচার-গ্রন্থনার সাধারণ আকার।
_ABSOLUTE_DATE_RE = re.compile(
    r"[\"'](\d{4}-\d{2}-\d{2})([T ]\d{2}:\d{2}(:\d{2})?)?Z?[\"']"
)
TEST_SUFFIXES = (".test.", ".spec.", "_test.")
SCAN_EXTENSIONS = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".py"}
MAX_FILE_BYTES = 512_000


def is_test_file(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith(tuple(s + ext for s in TEST_SUFFIXES for ext in ())) or any(
        marker in name for marker in TEST_SUFFIXES
    ) and path.suffix.lower() in SCAN_EXTENSIONS


def scan_file(path: Path, today: str) -> list[tuple[int, str]]:
    """(লাইন, তারিখ) জোড়া — ৯০ দিনের বেশি পুরনো বা ভবিষ্যৎ absolute তারিখ।"""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return []
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    if not is_test_file(path):
        return []
    out: list[tuple[int, str]] = []
    for match in _ABSOLUTE_DATE_RE.finditer(text):
        date = match.group(1)
        # বাংলা: ৯০ দিনের বেশি দূরের তারিখ = বয়স-ভাঙা ঝুঁকি; নিকটবর্তীটা ছোঁড়া নয়।
        try:
            from datetime import datetime as _dt

            fixture = _dt.strptime(date, "%Y-%m-%d").date()
            ref = _dt.strptime(today, "%Y-%m-%d").date()
        except ValueError:
            continue
        delta_days = abs((ref - fixture).days)
        if delta_days > 90:
            line = text.count("\n", 0, match.start()) + 1
            out.append((line, date))
    return out


def self_test() -> int:
    import tempfile
    from datetime import date as _date
    from datetime import datetime as _dt

    today = "2026-11-29"
    old = (_dt.strptime(today, "%Y-%m-%d").date().toordinal() - 200)
    old_date = _date.fromordinal(old).isoformat()
    with tempfile.NamedTemporaryFile("w", suffix=".test.tsx", delete=False) as fh:
        fh.write(f"const t = '{old_date}T10:00:00Z';\nconst near = '2026-11-20T00:00:00Z';\n")
        fixture_path = Path(fh.name)
    with tempfile.NamedTemporaryFile("w", suffix=".tsx", delete=False) as fh:
        fh.write(f"const t = '{old_date}T10:00:00Z';\n")  # টেস্ট-ফাইল নয় → স্ক্যান-বহির্ভূত
        non_test_path = Path(fh.name)
    try:
        hits = scan_file(fixture_path, today)
        assert len(hits) == 1 and hits[0][1] == old_date, hits  # near date stays silent  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert scan_file(non_test_path, today) == []  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        print("[test-date-guard] self-test PASS (aged fixture flagged, near + non-test silent)")
        return 0
    except AssertionError as exc:
        print(f"[test-date-guard] self-test FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        fixture_path.unlink(missing_ok=True)
        non_test_path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", nargs="*", default=[], help="changed files")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    from datetime import datetime

    today = datetime.now().strftime("%Y-%m-%d")
    targets = [Path(f) for f in args.files if Path(f).exists() and Path(f).suffix.lower() in SCAN_EXTENSIONS]
    warnings = 0
    for path in targets:
        for line, date in scan_file(path, today):
            warnings += 1
            print(
                f"::warning file={path},line={line}::hardcoded fixture date {date} ages with the clock — "
                "age-window tests will break later; prefer relative offsets with vi.useFakeTimers()/setSystemTime"
            )
    print(f"[test-date-guard] {warnings} warning(s) across {len(targets)} changed test file(s) — advisory only, never blocks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
