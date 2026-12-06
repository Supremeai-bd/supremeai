#!/usr/bin/env python3
"""K1.5 — provider-key growth guard (owner unified-key plan, Issue #996 P1.x).

বাংলা: K1.1-এর কমিটেড baseline (scripts/ci/provider_key_inventory.json) এখন
growth-র‍্যাচেট। শেষ-অবস্থা: provider key read/send শুধু অনুমোদিত চোকপয়েন্টে
(gateway providerVault/pool manifest + core llm_gateway) — বাকি সব pending_migration।

Fail-closed নিয়ম (চুক্তি):
  1. নতুন কোনো read/send কল-সাইট ফাইল (baseline-এ নেই) → FAIL (নতুন ঋণ নিষিদ্ধ);
  2. pending_migration সংখ্যা baseline থেকে বাড়লে → FAIL (র‍্যাচেট কেবল ছোট হয়);
  3. চোকপয়েন্ট-ফাইল সেট বদলালে → FAIL (নীরব গ্রো/শ্রিংক নিষিদ্ধ — বদল
     --update-baseline দিয়ে স্পষ্ট, রিভিউযোগ্য);
  4. মোট ফাইল-সংখ্যা বাড়লে → FAIL।

কমানো (shrink) সবসময় স্বাগত — মাইগ্রেশন হলে baseline নিজে থেকে ছোট হিসেব হয়।
Deliberate re-baseline: `--update-baseline` (union-নয় — এটি fresh scan-এর
সম্পূর্ণ প্রতিস্থাপন, growth লাউড-প্রিন্ট হয়)। Stdlib-only, offline, hermetic
self-test সহ (`--self-test`)।
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from provider_key_inventory import build_inventory  # noqa: E402

BASELINE_PATH = Path(__file__).resolve().parent / "provider_key_inventory.json"


def _path_set(inv: dict, role_filter: tuple[str, ...] = ("read", "send")) -> set[str]:
    return {f["path"] for f in inv["files"] if f["role"] in role_filter}


def check_growth(baseline: dict, live: dict) -> tuple[bool, list[str]]:
    """বিশুদ্ধ ফাংশন: (passed, failures) — guard-এর চার নিয়ম।"""
    failures: list[str] = []
    old_paths = _path_set(baseline)
    new_paths = _path_set(live)
    added = sorted(new_paths - old_paths)
    if added:
        failures.append(
            f"NEW key call-site(s) beyond baseline ({len(added)}): "
            + ", ".join(added[:10])
            + " — migrate to the SUPREMEAI_API_KEY chokepoints instead of reading raw provider keys."
        )
    base_pending = int(baseline["totals"]["pending_migration"])
    live_pending = int(live["totals"]["pending_migration"])
    if live_pending > base_pending:
        failures.append(
            f"pending_migration grew: {base_pending} → {live_pending} (ratchet only shrinks)."
        )
    base_choke = {f["path"] for f in baseline["files"] if f["chokepoint"]}
    live_choke = {f["path"] for f in live["files"] if f["chokepoint"]}
    if live_choke != base_choke:
        grown = sorted(live_choke - base_choke)
        shrunk = sorted(base_choke - live_choke)
        failures.append(
            "chokepoint set drifted: "
            + (f"+{grown} " if grown else "")
            + (f"-{shrunk}" if shrunk else "")
            + " — re-baseline explicitly with --update-baseline if deliberate."
        )
    base_total = int(baseline["totals"]["files_with_provider_keys"])
    live_total = int(live["totals"]["files_with_provider_keys"])
    if live_total > base_total:
        failures.append(
            f"total key-referencing files grew: {base_total} → {live_total}."
        )
    return (len(failures) == 0, failures)


def run_guard(root: Path, baseline_path: Path = BASELINE_PATH) -> tuple[bool, list[str]]:
    if not baseline_path.is_file():
        return False, [f"baseline missing: {baseline_path}"]
    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return False, [f"baseline unreadable ({exc.__class__.__name__}) — fail-closed."]
    live = build_inventory(root)
    return check_growth(baseline, live)


def _self_test() -> int:
    """Hermetic চুক্তি-প্রমাণ: ৪ নিয়মের প্রতিটি fail + পাস-পথ।"""
    base = {
        "totals": {"files_with_provider_keys": 2, "pending_migration": 1, "roles": {"send": 2}},
        "files": [
            {"path": "svc/a.py", "role": "send", "providers": ["openai"], "chokepoint": False},
            {"path": "core/llm/llm_gateway/r.py", "role": "send", "providers": ["openai"], "chokepoint": True},
        ],
        "pending_migration_paths": ["svc/a.py"],
    }

    def clone() -> dict:
        return json.loads(json.dumps(base))

    # পাস: অপরিবর্তিত / shrink (pending মাইগ্রেট হয়ে কমেছে; চোকপয়েন্ট অক্ষত)
    ok, fails = check_growth(base, clone())
    assert ok, fails  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    shrunk = clone()
    shrunk["files"] = [f for f in shrunk["files"] if f["chokepoint"]]
    shrunk["totals"] = {"files_with_provider_keys": 1, "pending_migration": 0, "roles": {"send": 1}}
    shrunk["pending_migration_paths"] = []
    ok, fails = check_growth(base, shrunk)
    assert ok, f"shrink must pass: {fails}"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # নিয়ম ১: নতুন call-site
    grown = clone()
    grown["files"].append({"path": "new/b.py", "role": "send", "providers": [], "chokepoint": False})
    ok, fails = check_growth(base, grown)
    assert not ok and any("NEW key call-site" in f for f in fails)  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # নিয়ম ২: pending বৃদ্ধি
    grown = clone()
    grown["totals"]["pending_migration"] = 2
    ok, fails = check_growth(base, grown)
    assert not ok and any("pending_migration grew" in f for f in fails)  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # নিয়ম ৩: chokepoint drift
    grown = clone()
    grown["files"] = [f for f in grown["files"] if not f["chokepoint"]]
    grown["files"].append({"path": "other/c.py", "role": "send", "providers": [], "chokepoint": True})
    ok, fails = check_growth(base, grown)
    assert not ok and any("chokepoint set drifted" in f for f in fails)  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # নিয়ম ৪: মোট বৃদ্ধি (নতুন config-ফাইলও গণনায় পড়ে)
    grown = clone()
    grown["totals"]["files_with_provider_keys"] = 3
    ok, fails = check_growth(base, grown)
    assert not ok and any("grew" in f for f in fails)  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # run_guard fail-closed: অনুপস্থিত baseline
    with tempfile.TemporaryDirectory() as tmp:
        ok, fails = run_guard(Path(tmp), Path(tmp) / "absent.json")
        assert not ok and "baseline missing" in fails[0]  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    print("provider_key_growth_guard self-test: PASS (4 rules fail-closed + shrink passes)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="K1.5 provider-key growth guard")
    parser.add_argument("--self-test", action="store_true", help="hermetic contract proof")
    parser.add_argument("--update-baseline", action="store_true",
                        help="deliberate re-baseline from a fresh live scan (reviewable)")
    parser.add_argument("--root", default=str(REPO_ROOT))
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    root = Path(args.root).resolve()
    if args.update_baseline:
        live = build_inventory(root)
        BASELINE_PATH.write_text(json.dumps(live, indent=2) + "\n", encoding="utf-8")
        print(f"::warning::K1.5 baseline re-recorded: {live['totals']['files_with_provider_keys']} files, "
              f"{live['totals']['pending_migration']} pending — review the diff as a deliberate ratchet move.")
        return 0

    ok, failures = run_guard(root)
    if ok:
        print("OK: provider-key growth guard — no new call-sites, ratchet intact.")
        return 0
    print("FAIL: provider-key growth guard (K1.5):")
    for f in failures:
        print(f"   - {f}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
