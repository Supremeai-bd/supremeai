#!/usr/bin/env python3
"""dev_verify — এক command-এ local read-only health gate।

FounderOS `scripts/fos/dev-verify` প্যাটার্ন: পুরো stack-এর health একবারে
দেখে, প্রথম ভাঙা জায়গায় নয় — সব check-এর সারি ছাপে। এখানে চারটি check:
agent catalog (--check), detector measurement, connections board,
verification labs। কিছুই লেখে না (labs-ও read-only probe)।

Usage: python3 ops/ci/dev_verify.py [--json] [--skip-labs] [--lab-timeout SEC]
Exit: কোনো check fail হলে 1, নইলে 0 (skip fail নয়)।
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run_child(args: list[str], timeout: int) -> tuple[int, str, str]:
    """(exit, stdout, stderr); timeout/OSError হলে exit=-1।"""
    try:
        proc = subprocess.run([sys.executable, *args], cwd=str(ROOT),
                              capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except (subprocess.TimeoutExpired, OSError) as exc:
        return -1, "", f"{type(exc).__name__}: {exc}"


def _row(name: str, passed: bool, detail: str, **extra) -> dict:
    row = {"name": name, "status": "pass" if passed else "fail", "detail": detail}
    row.update(extra)
    return row


def check_catalog() -> dict:
    rc, out, err = _run_child(["ops/ci/generate_agent_catalog.py", "--check"], timeout=180)
    last = (out.strip().splitlines() or err.strip().splitlines() or [""])[-1]
    return _row("agent_catalog", rc == 0, last[:160] or f"exit={rc}")


def check_detectors() -> dict:
    rc, out, _err = _run_child(["ops/ci/measure_detectors.py", "--json"], timeout=300)
    try:
        summary = json.loads(out)["summary"]
        detail = (f"{summary['passed']}/{summary['cases']} cases pass "
                  f"(rate={summary['pass_rate_pct']}%)")
        return _row("detector_measurement", rc == 0 and summary["passed"] == summary["cases"], detail)
    except (json.JSONDecodeError, KeyError, TypeError):
        return _row("detector_measurement", False, f"exit={rc}, summary JSON মেলেনি")


def check_connections() -> dict:
    rc, out, _err = _run_child(["ops/ci/connections_check.py", "--json"], timeout=60)
    try:
        summary = json.loads(out)["summary"]
        detail = (f"connected={summary['connected']} "
                  f"not_configured={summary['not_configured']} total={summary['total']}")
        return _row("connections_board", rc == 0, detail)
    except (json.JSONDecodeError, KeyError, TypeError):
        return _row("connections_board", False, f"exit={rc}, board JSON মেলেনি")


def check_labs(*, skip: bool, timeout: int) -> dict:
    if skip:
        return {"name": "verification_labs", "status": "skip", "detail": "--skip-labs"}
    spec = importlib.util.spec_from_file_location(
        "dev_verify_labs", ROOT / "ops/ci/verification_labs.py")
    labs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = labs
    spec.loader.exec_module(labs)
    results = []
    for entry in labs.LABS:
        result = labs.run_lab(ROOT, *entry, timeout=timeout)
        results.append({"name": result["name"], "status": result["status"]})
    passed = sum(1 for r in results if r["status"] == "pass")
    detail = f"pass={passed} fail={len(results) - passed} of {len(results)} labs"
    return _row("verification_labs", passed == len(results), detail, labs=results)


def _line(row: dict) -> str:
    return f"[{row['status']}] {row['name']} — {row['detail']}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    ap.add_argument("--skip-labs", action="store_true", help="verification labs ধাপ এড়িয়ে যান")
    ap.add_argument("--lab-timeout", type=int, default=180, help="প্রতি lab-এর timeout (সেকেন্ড)")
    args = ap.parse_args(argv)

    checks = [
        check_catalog(),
        check_detectors(),
        check_connections(),
        check_labs(skip=args.skip_labs, timeout=args.lab_timeout),
    ]
    payload = {
        "schema": 1,
        "checks": checks,
        "summary": {
            "pass": sum(1 for c in checks if c["status"] == "pass"),
            "fail": sum(1 for c in checks if c["status"] == "fail"),
            "skip": sum(1 for c in checks if c["status"] == "skip"),
            "total": len(checks),
        },
    }
    if args.json:
        for row in checks:
            print(_line(row), file=sys.stderr)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for row in checks:
            print(_line(row))
        print(f"dev_verify: pass={payload['summary']['pass']} "
              f"fail={payload['summary']['fail']} skip={payload['summary']['skip']}")
    return 1 if payload["summary"]["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
