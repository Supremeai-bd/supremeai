#!/usr/bin/env python3
"""Ruff debt ratchet — legacy lint findings can only shrink (adoption roadmap)।

বাংলা: CI ইতিমধ্যে fatal subset (`E9,F63,F7,F82`) blocking করে; বাকি all-rules
findings (~4K legacy) advisory হিসেবে জমে আছে। এই guard-এর কাজ সেই সংখ্যাটাকে
ratchet-এ আটকানো: baseline (`config/ruff_baseline.json`) শুধু
`--update-baseline` দিয়ে কমানো যায়; সংখ্যা বাড়লে `--check` fail করে। Golden
floors / known-red baseline-এর একই প্যাটার্ন — debt freeze নয়, shrink-only।

Scope = CI-এর lint scope-এর হুবহু (Makefile `lint` target অনুযায়ী):
`apps/core apps/gateway apps/browser ops/ci`, all rules।

মনে রাখা: ruff version বদলালে count drift করতে পারে — baseline-এ version
রেকর্ড থাকে; mismatch-এ সতর্কবার্তা আসে কিন্তু enforce সংখ্যা দিয়েই হয়
(বৃদ্ধি মানেই regression, নতুন rule যোগ হলে baseline deliberate re-pin)।
"""

from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404 - fixed argv, no shell
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = ROOT / "config" / "ruff_baseline.json"
SCOPE = ["apps/core", "apps/gateway", "apps/browser", "ops/ci"]


def evaluate(current: int, baseline: int) -> tuple[bool, str]:
    """Pure verdict: current <= baseline হলে OK (shrink-or-equal), নাহলে regression।"""
    if current <= baseline:
        return True, f"ruff findings {current} <= baseline {baseline} (delta {current - baseline})"
    return False, f"ruff findings {current} > baseline {baseline} (+{current - baseline}) — debt grew; fix or justify an explicit baseline raise (--force)"


def load_baseline(path: Path = BASELINE_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_baseline(count: int, version: str, path: Path = BASELINE_PATH) -> Path:
    payload = {
        "count": count,
        "ruff_version": version,
        "scope": SCOPE,
        "note": (
            "All-rules ruff findings on the CI lint scope. Shrink-only ratchet: "
            "lower via --update-baseline in the same PR that fixes findings; "
            "raising requires --force and a reason in the PR body."
        ),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _run_ruff(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(  # nosec B603 - fixed argv list, no shell
        ["ruff", *args], cwd=ROOT, capture_output=True, text=True, timeout=600, check=False
    )


def ruff_version() -> str:
    proc = _run_ruff(["--version"])
    if proc.returncode != 0:
        raise RuntimeError(f"ruff --version failed: {proc.stderr.strip()[:200]}")
    return proc.stdout.strip()


def count_findings(scope: list[str] | None = None) -> int:
    proc = _run_ruff(["check", *(scope or SCOPE), "--output-format=json"])
    if proc.returncode not in (0, 1):  # ruff exits 1 when findings exist — normal
        raise RuntimeError(f"ruff check failed (exit {proc.returncode}): {proc.stderr.strip()[:300]}")
    return len(json.loads(proc.stdout or "[]"))


def _self_test() -> int:
    cases = [
        (evaluate(10, 10)[0], True),
        (evaluate(9, 10)[0], True),
        (evaluate(11, 10)[0], False),
        (evaluate(0, 0)[0], True),
    ]
    ok = all(got is want for got, want in cases)
    # baseline schema sanity (offline — ruff চালায় না)
    try:
        bl = load_baseline()
        ok = ok and isinstance(bl.get("count"), int) and bl.get("scope") == SCOPE
    except Exception as exc:  # self-test failure must be visible, not silent
        print(f"self-test baseline load failed: {exc}")
        ok = False
    print("ruff_ratchet self-test:", "OK" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ruff debt ratchet (shrink-only baseline)")
    parser.add_argument("--check", action="store_true", help="fail if findings exceed baseline")
    parser.add_argument("--update-baseline", action="store_true", help="rewrite baseline to current count (shrink only)")
    parser.add_argument("--force", action="store_true", help="allow raising the baseline (deliberate re-pin)")
    parser.add_argument("--self-test", action="store_true", help="offline pure-logic checks and exit")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()
    if not (args.check or args.update_baseline):
        parser.error("one of --check / --update-baseline / --self-test is required")

    try:
        version = ruff_version()
        current = count_findings()
    except (RuntimeError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(f"ruff_ratchet error: {exc}", file=sys.stderr)
        return 2

    baseline = load_baseline() if BASELINE_PATH.exists() else {"count": -1, "ruff_version": "", "scope": SCOPE}
    if version != baseline.get("ruff_version"):
        print(
            f"warning: ruff version drift ({baseline.get('ruff_version')!r} -> {version!r}); "
            "count comparison still enforced — re-pin baseline deliberately if rules changed",
            file=sys.stderr,
        )

    if args.update_baseline:
        old = baseline.get("count", -1)
        if current > old and not args.force:
            print(
                f"refusing to raise baseline {old} -> {current} without --force "
                "(fix findings, or justify the raise in the PR body)",
                file=sys.stderr,
            )
            return 2
        write_baseline(current, version)
        print(f"baseline updated: {old} -> {current} (ruff {version})")
        return 0

    ok, verdict = evaluate(current, int(baseline.get("count", -1)))
    print(verdict)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
