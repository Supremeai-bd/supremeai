#!/usr/bin/env python3
"""import_contract_guard.py — run the `.importlinter` domain-boundary contracts (#1791).

বাংলা সারমর্ম (কেন এই ফাইল):
  `.importlinter` ২০২৬-১০-২৮-এ লেখা হয়েছিল এবং `requirements-dev.txt`-এ
  `import-linter==2.15` pin করা আছে — কিন্তু `lint-imports` **কোনো workflow-এ
  বা এই রোস্টার-এ কখনো wired ছিল না**। ফলে কনফিগটা ছিল decorative:
  ২০২৬-১২-০৭-এর অডিটে প্রথমবার চালিয়ে দেখা যায় একটা contract **BROKEN**
  (`core domain must never import outer gateway transport layer`) —
  কেউ টের পায়নি।

  এই wrapper সেটা বন্ধ করে: শীর্ষ-স্তরের রোস্টার শুধু `python scripts/ci/*.py`
  شكلের entry নেয় (wiring_integrity_guard-এর চুক্তি), তাই `lint-imports`-কে
  সরাসরি entry হিসেবে না রেখে এখান থেকে ডাকা হয়।

Exit code চুক্তি (fail-closed):
  0 — সব contract kept (অথবা `--allow-missing-engine`-এ import-linter নেই)
  1 — অন্তত একটি contract broken
  2 — import-linter ইনস্টল নেই **এবং** `--allow-missing-engine` দেওয়া হয়নি

  ⚠️ `--allow-missing-engine` শুধু লোকাল ডেভ-এর জন্য (যেখানে requirements-dev
  ইনস্টল করা নেই)। CI-তে কখনো ওই ফ্ল্যাগ দেওয়া যাবে না — নাহলে engine না
  থাকাটাই চুপচাপ পাস হয়ে যাবে, যা ঠিক সেই bug-ই যেটা এই গার্ড সারাতে এসেছে।
"""

from __future__ import annotations

import argparse
import shutil
import subprocess  # nosec B404 - static argv list, no shell, trusted binary
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG = REPO_ROOT / ".importlinter"


def _engine() -> str | None:
    """`lint-imports` বাইনারি খুঁজে বের করে (PATH-এ বা sys.executable-এর পাশে)।"""
    found = shutil.which("lint-imports")
    if found:
        return found
    sibling = Path(sys.executable).parent / "lint-imports"
    return str(sibling) if sibling.is_file() else None


def run(check: bool = True, allow_missing_engine: bool = False) -> int:
    if not CONFIG.is_file():
        print(f"::error::import-contract: {CONFIG.name} missing — the boundary gate has no config")
        return 1
    engine = _engine()
    if engine is None:
        msg = (
            "import-contract: import-linter is not installed "
            "(pip install -r requirements-dev.txt | import-linter==2.15)"
        )
        if allow_missing_engine and not check:
            print(f"[SKIP] {msg} — --allow-missing-engine given (local dev only)")
            return 0
        print(f"::error::{msg} — refusing to pass silently")
        return 2

    # `--no-cache`: contract verdict must never be served from a stale run cache.
    proc = subprocess.run(  # nosec B603 - static argv, trusted binary, no shell
        [engine, "--no-cache"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    print(out.rstrip())
    if proc.returncode == 0:
        print("import-contract: PASS — all .importlinter contracts kept")
        return 0
    print("::error::import-contract: FAIL — at least one domain boundary is broken (see above)")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the .importlinter boundary contracts")
    parser.add_argument("--check", action="store_true", help="live run against the repo (CI path)")
    parser.add_argument(
        "--allow-missing-engine",
        action="store_true",
        help="local dev only: pass when import-linter is not installed",
    )
    args = parser.parse_args(argv)
    return run(check=args.check, allow_missing_engine=args.allow_missing_engine)


if __name__ == "__main__":
    raise SystemExit(main())
