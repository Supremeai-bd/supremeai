#!/usr/bin/env python3
"""ops/ci/battery_status_summary.py — ব্যাটারি কেন থেমেছে, সৎ ভাষায় (#2139)।

`/tmp/pr-coverage.json` না থাকলে coverage-গেট আগে সবসময় বলত "the battery step
did not produce coverage" — যা **কারণ নয়, উপসর্গ**। মাপা (run `48688624477`,
attempt 1 ও 2): ৯০০s-এ job কাটা পড়লে coverage লেখাই হয় না, অথচ আসল ঘটনা
ছিল একটা টেস্ট ঝুলে থাকা। এই স্ক্রিপ্ট deadline-guard-এর লেখা
`/tmp/pr-battery-status.json` পড়ে আসল কারণ ছাপে, আর GitHub-এর error annotation-ও
সত্যি করে তোলে — যাতে পরের মানুষ ১৫ মিনিট খুঁজে না বোঝে "কভারেজ কেন নেই"।

কোনো status ফাইল না থাকলে (পুরনো ব্যাটারি, প্রথম রান) হট্টগোল না করে
এক লাইনে বলে বেরিয়ে যায় — exit code সবসময় 0 (diagnostic, gate নয়)।
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HALT_EXPLAIN = {
    "deadline-abort": (
        "the battery was stopped by its own wall-clock budget — the tests did not "
        "finish; the faulthandler dump earlier in this job names the test that was "
        "running (this is a hang, not a coverage regression)"
    ),
    "stall-abort": (
        "no test made progress for longer than the stall limit (well above the "
        "per-test --timeout), so the battery was stopped early instead of waiting out "
        "its budget — a hang pytest-timeout could not interrupt; `where` below names it"
    ),
    "hard-kill": (
        "the battery ignored SIGABRT and had to be SIGKILLed at its budget — a test "
        "is blocked in a way pytest-timeout could not interrupt"
    ),
}


def _read_status(path: Path):
    """status ফাইল পড়ে (status, error_line) — error_line থাকলে status None।"""
    if not path.is_file():
        return None, (
            f"(no budget-guard status at {path.resolve()} — the battery never ran "
            "through ops/ci/run_pytest_budgeted.py, so the cause is unknown)"
        )
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"(budget-guard status unreadable: {exc})"


def summarize(status_path: str | Path) -> list[str]:
    """status ফাইল → মানুষের-পাঠ্য লাইন (খালি লিস্ট = কিছু বলার নেই)।"""
    status, error_line = _read_status(Path(status_path))
    if error_line is not None:
        return [error_line]

    lines = ["budget-guard status:"]
    for key in ("outcome", "pytest_exit", "elapsed_seconds", "halted_by", "where"):
        lines.append(f"  {key}={status.get(key)}")
    outcome = status.get("outcome")
    if outcome in HALT_EXPLAIN:
        lines.append(f"  → {HALT_EXPLAIN[outcome]}")
    elif outcome == "clean":
        lines.append(
            "  → pytest exited on its own but wrote no coverage JSON — check the "
            "coverage arguments on the battery step"
        )
    return lines


DEFAULT_STATUS_JSON = "/tmp/pr-battery-status.json"  # nosec B108 - গেটের নিজের ইনপুট


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in args
    args = [a for a in args if a != "--json"]
    path = args[0] if args else DEFAULT_STATUS_JSON
    lines = summarize(path)
    if as_json:
        for line in lines:
            print(line, file=sys.stderr)
        status, error_line = _read_status(Path(path))
        print(json.dumps({"path": str(path), "exists": Path(path).is_file(),
                          "status": status, "error": error_line, "lines": lines},
                         ensure_ascii=False, indent=2))
        return 0
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
