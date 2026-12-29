#!/usr/bin/env python3
"""Silent failure guard — blocks suppression of critical failures.

Enforces:
1. CI workflows must not use '|| true' on test or guard commands.
2. Code must not silently discard exceptions without logging or explicit reason.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parents[2]


def check_workflows() -> list[str]:
    violations = []
    wf_dir = REPO_ROOT / ".github" / "workflows"
    if not wf_dir.exists():
        return violations

    crit_pattern = re.compile(r"(pytest|run_all_guards|check_critical_invariants|boundary_sanitization).*?\|\|\s*true", re.IGNORECASE)

    for yml in wf_dir.glob("*.yml"):
        content = yml.read_text(encoding="utf-8", errors="replace")
        for idx, line in enumerate(content.splitlines(), start=1):
            if crit_pattern.search(line):
                violations.append(f"{yml.relative_to(REPO_ROOT)}:{idx}: {line.strip()}")

    return violations


def check_empty_excepts() -> list[str]:
    violations = []
    scan_dirs = [REPO_ROOT / "apps" / "core", REPO_ROOT / "apps" / "gateway"]  # বাংলা (অডিট 2026-12-30): #2567 reorg-পরের আসল পথ — আগের পথে স্ক্যান করে ফাঁকা পাস করত
    exclude = {"tests", "test", "mock", ".venv", "venv", "node_modules", ".pytest_cache", "docs"}

    empty_except = re.compile(r"except\s+Exception(\s+as\s+\w+)?:\s*\n\s*pass\b")

    for s_dir in scan_dirs:
        if not s_dir.exists():
            continue
        for py_path in s_dir.rglob("*.py"):
            if set(py_path.parts).intersection(exclude):
                continue
            content = py_path.read_text(encoding="utf-8", errors="replace")
            matches = list(empty_except.finditer(content))
            for m in matches:
                lineno = content[: m.start()].count("\n") + 1
                violations.append(f"{py_path.relative_to(REPO_ROOT)}:{lineno}: bare unhandled exception pass")

    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description="Silent failure policy guard")
    parser.add_argument("--check", action="store_true", help="Perform check")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args()
    dest = sys.stderr if args.json else sys.stdout
    def _emit(payload: dict) -> None:
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))

    wf_errors = check_workflows()
    if wf_errors:
        print("[FAIL] silent_failure_guard: Found suppressed CI failures with '|| true':", file=dest)
        for err in wf_errors:
            print(f"  - {err}", file=dest)
        _emit({"ok": False, "stage": "workflows", "errors": wf_errors})
        return 1

    # বাংলা: আগে এই চেকটি মৃত ছিল (main() কল করত না) — ফলে `except Exception: pass`
    # থাকলেও guard PASS দিত। এখন কল করা হয়, তাই core/ gateway/-এ নীরব পাস আটকায়।
    except_errors = check_empty_excepts()
    if except_errors:
        print("[FAIL] silent_failure_guard: Found bare 'except Exception: pass' (silent):", file=dest)
        for err in except_errors:
            print(f"  - {err}", file=dest)
        _emit({"ok": False, "stage": "empty_excepts", "errors": except_errors})
        return 1

    print("[PASS] silent_failure_guard: PASS", file=dest)
    _emit({"ok": True, "errors": []})
    return 0


if __name__ == "__main__":
    sys.exit(main())
