#!/usr/bin/env python3
"""runtime_version_guard — CI, Docker আর টাইপ-চেকার একই Python-এ চলুক।

বাংলা (অডিট ২০২৬-১২-০৯, P0-২): টেস্ট-স্যুট Python **3.11**-এ চলত, প্রোডাকশন
ইমেজ `core/Dockerfile` ছিল `python:3.12-slim` — অর্থাৎ ৩৬টি CI জব আর আসল
রানটাইম আলাদা ইন্টারপ্রিটারে। এর ফল দুটোই নীরব:

* **ভুয়া-সবুজ:** stdlib-পরিবর্তন (3.12-এ `datetime.utcnow()` deprecation,
  `distutils` অপসারণ, 3.12-এর নতুন `SyntaxWarning`) CI-তে ধরা পড়ত না — শুধু
  ডিপ্লয়ের পরে প্রোডাকশনে।
* **ভুয়া-লাল:** 3.12-এ ঠিক থাকা কোড 3.11-এ ব্যর্থ হয়ে ডেভেলপারকে ভুল জায়গায়
  খুঁজতে বাধ্য করত।

লক্ষ্য একটাই: **একটি** canonical ভার্সন (এখানে `3.12`), আর সেটিই workflow,
composite action, Dockerfile, `pyproject.toml` (Poetry python + mypy) ও
`requires-python` — সবখানে। ডকুমেন্টেশন/লগে পুরনো ভার্সনের উল্লেখ থাকলে সেটি
FAIL নয় (ইতিহাস), কিন্তু **চালানোর** কোনো জায়গায় ভিন্ন ভার্সন থাকলে FAIL।

ব্যবহার:
    python3 scripts/ci/runtime_version_guard.py            # CI
    python3 scripts/ci/runtime_version_guard.py --report   # শুধু মানচিত্র

Exit: 0 = সব জায়গায় canonical; 1 = বিচ্যুতি; 2 = canonical নির্ধারণ করা যায়নি।
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# প্রোডাকশন ইমেজই SSOT — CI-তে যা চলে তা যেন ঠিক যা ডিপ্লয় হয়।
DOCKERFILE = ROOT / "apps" / "core" / "Dockerfile"
PYPROJECT = ROOT / "apps" / "core" / "pyproject.toml"
# C2 (#2076): CI-পক্ষের একমাত্র ভার্সন-উৎস (workflows/composites এখান থেকে পড়ে)।
# canonical তবুও Dockerfile — উভয় জায়গার মিল এই গার্ডই ধরে।
PYTHON_VERSION_FILE = ROOT / ".python-version"


def canonical_version() -> str | None:
    """Dockerfile base image থেকে canonical Python ভার্সন (3.12 → "3.12")।"""
    try:
        text = DOCKERFILE.read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r"^FROM\s+python:(\d+\.\d+)", text, flags=re.MULTILINE)
    return match.group(1) if match else None


def _pins(path: Path) -> list[tuple[int, str]]:
    """ফাইলের প্রতিটি Python-ভার্সন পিন: (লাইন, ভার্সন)।"""
    found: list[tuple[int, str]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        for pattern in (
            r"^\s*PYTHON_VERSION:\s*['\"]?(\d+\.\d+)",
            r"^\s*python-version:\s*['\"]?(\d+\.\d+)",
            r"^\s*default:\s*['\"]?(\d+\.\d+)\s*['\"]?$",
        ):
            m = re.match(pattern, line)
            if m:
                found.append((lineno, m.group(1)))
    return found


def _pyproject_pins() -> list[tuple[str, str]]:
    """pyproject-এর Poetry minimum python ও mypy python_version।

    বাংলা: দুটো ভিন্ন অর্থ — `[tool.poetry].python` একটি **সর্বনিম্ন সীমা**
    (সমর্থিত ইন্টারপ্রিটারের ব্যাপ্তি), তাই সেটি canonical-এর *উপরে* হলেই ভুল
    (তাহলে CI/ডকার যা চালায় তা-ই constraint-এ অবৈধ); কম হলে ঠিক আছে, কেবল
    রিপোর্টে দেখানো হয়। আর `[tool.mypy].python_version` হলো *লক্ষ্য* ইন্টারপ্রিটার
    — সেটি canonical-এর সাথে হুবহু মিলতেই হবে, নইলে 3.12-এর stdlib সিগনেচার ধরে
    টাইপ-চেক হয় না (ওই অন্ধতাই আসল অডিট-ফাইন্ডিং)।
    """
    out: list[tuple[str, str]] = []
    try:
        text = PYPROJECT.read_text(encoding="utf-8")
    except OSError:
        return out
    m = re.search(r'^python\s*=\s*"[\^~>=<]*?(\d+\.\d+)"', text, flags=re.MULTILINE)
    if m:
        out.append(("pyproject [tool.poetry].python (minimum)", m.group(1)))
    m = re.search(r'^python_version\s*=\s*"(\d+\.\d+)"', text, flags=re.MULTILINE)
    if m:
        out.append(("pyproject [tool.mypy].python_version", m.group(1)))
    return out


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _python_version_file_pin() -> tuple[str, int, str] | None:
    """.python-version ফাইলের পিন: (".python-version", ১লাইন, "3.12")।"""
    try:
        text = PYTHON_VERSION_FILE.read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.match(r"\s*(\d+\.\d+)", text)
    if not match:
        return None
    return (".python-version", 1, match.group(1))


def collect() -> tuple[str | None, list[tuple[str, int, str]]]:
    canonical = canonical_version()
    pins: list[tuple[str, int, str]] = []
    pv_pin = _python_version_file_pin()
    if pv_pin is not None:
        pins.append(pv_pin)
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        rel = path.relative_to(ROOT).as_posix()
        pins.extend((rel, line, ver) for line, ver in _pins(path))
    for path in sorted((ROOT / ".github" / "actions").glob("*/action.yml")):
        rel = path.relative_to(ROOT).as_posix()
        pins.extend((rel, line, ver) for line, ver in _pins(path))
    return canonical, pins


def check() -> int:
    canonical = canonical_version()
    if canonical is None:
        print(
            f"FAIL(2): cannot read the base image from {DOCKERFILE.relative_to(ROOT)}",
            file=sys.stderr,
        )
        return 2

    workflow_files = list((ROOT / ".github" / "workflows").glob("*.yml"))
    action_files = list((ROOT / ".github" / "actions").glob("*/action.yml"))
    if not workflow_files and not action_files:
        print(
            "FAIL(2): found zero workflow/action files — the workflow globs are wrong",
            file=sys.stderr,
        )
        return 2
    if _python_version_file_pin() is None:
        print(
            "FAIL(2): .python-version missing or unparsable — it is the single "
            "CI python-version source (#2076); canonical stays core/Dockerfile",
            file=sys.stderr,
        )
        return 2

    _, pins = collect()

    failures = [
        f"{rel}:{line}: python {ver} != {canonical}"
        for rel, line, ver in pins
        if ver != canonical
    ]
    notes: list[str] = []
    canonical_t = _version_tuple(canonical)
    for where, ver in _pyproject_pins():
        if ver == canonical:
            continue
        if "minimum" in where and _version_tuple(ver) < canonical_t:
            notes.append(
                f"{where}: {ver} (canonical {canonical} still satisfies this range)"
            )
        else:
            failures.append(f"{where}: python {ver} != {canonical}")

    if failures:
        print(
            f"FAIL: {len(failures)} runtime-version drift(s); canonical is {canonical}",
            file=sys.stderr,
        )
        for item in failures:
            print(f"  ✗ {item}", file=sys.stderr)
        print(
            "\nঠিক: সব চালানোর-জায়গা একই ভার্সনে আনুন। প্রোডাকশন ইমেজ "
            f"(core/Dockerfile) হলো SSOT — ইচ্ছাকৃতভাবে বদলাতে চাইলে ইমেজ আগে বদলান, "
            "তারপর বাকিগুলো; কখনো শুধু CI বদলে প্রোডাকশন আলাদা রেখে দেবেন না।",
            file=sys.stderr,
        )
        return 1

    print(
        f"PASS: {len(pins)} workflow/action pin(s) + {len(_pyproject_pins())} pyproject pin(s) "
        f"on python {canonical} (the apps/core/Dockerfile base image)"
    )
    for note in notes:
        print(f"note: {note}")
    return 0


def report() -> int:
    canonical = canonical_version()
    _, pins = collect()
    print(f"canonical (apps/core/Dockerfile): {canonical}")
    print(f"{len(pins)} pin(s):")
    for rel, line, ver in pins:
        marker = "✓" if ver == canonical else "✗"
        print(f"  {marker} {rel}:{line} {ver}")
    for where, ver in _pyproject_pins():
        marker = "✓" if ver == canonical else "✗"
        print(f"  {marker} {where} {ver}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--report", action="store_true", help="print the version map")
    args = parser.parse_args(argv)
    return report() if args.report else check()


if __name__ == "__main__":
    sys.exit(main())
