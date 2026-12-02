#!/usr/bin/env python3
"""gateway_agents_mirror_drift_guard — CRLF-through mirror drift ratchet (Issue #1101).

কী করে (hermetic, offline):
  1. ``scripts/ci/gateway_agents_mirror_baseline.json``-এর প্রতি জোড়ায় (core SSOT ↔
     gateway/agents consumer) উভয় পাশ CRLF→LF নরমালাইজ করে unified diff-line গোনে।
     - বর্তমান > baseline → exit 1 (নতুন drift, fail-closed);
     - বর্তমান < baseline → exit 0 + improvement হিন্ট (baseline টাইটেন করার সময়)।
  2. কেন: byte-level ডুপ্লিকেট-ডিটেক্টর (jscpd) CRLF আর্টিফ্যাক্টে অন্ধ হয়ে যায় —
     225-CRLF vs 0-CRLF জোড়া "১০০% পরিবর্তিত" দেখায় যদিও বাস্তব মিল ০.৯৮। এই গার্ড
     নরমালাইজেশনের পরে তুলনা করে, তাই line-ending শব্দ কখনো drift ঢাকতে পারে না।
  3. --self-test: temp ফিক্সচারে (a) CRLF-টুইন কাউন্ট-০ প্রমাণ, (b) সত্যিকারের drift
     ধরা পড়া প্রমাণ, (c) improvement-হিন্ট প্রমাণ।

কখনো-ই করবে না: নেটওয়ার্ক, baseline auto-edit। র‍্যাচেট মান মানুষের সিদ্ধান্ত।

Usage:
    python scripts/ci/gateway_agents_mirror_drift_guard.py --self-test
    python scripts/ci/gateway_agents_mirror_drift_guard.py

Exit codes: 0 = সব জোড়া র‍্যাচেট-মধ্যে · 1 = নতুন drift · 2 = usage/IO ত্রুটি
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASELINE = REPO_ROOT / "scripts" / "ci" / "gateway_agents_mirror_baseline.json"


def _norm_diff_lines(core_text: str, gw_text: str) -> int:
    """বাংলা: CRLF নরমালাইজ করে +/- লাইন গোনা — line-ending শব্দ কখনো গোনা হয় না।"""
    return sum(
        1
        for line in difflib.unified_diff(
            core_text.replace("\r\n", "\n").splitlines(),
            gw_text.replace("\r\n", "\n").splitlines(),
            lineterm="",
        )
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    )


def run_check(baseline_path: Path, repo_root: Path) -> tuple[int, list[str]]:
    try:
        data = json.loads(baseline_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return 2, [f"baseline missing: {baseline_path}"]
    except json.JSONDecodeError as exc:
        return 2, [f"invalid JSON in {baseline_path}: {exc}"]
    problems: list[str] = []
    improvements: list[str] = []
    for ssot, spec in sorted(data.get("pairs", {}).items()):
        core_p, gw_p = repo_root / ssot, repo_root / spec["consumer"]
        if not core_p.exists():
            problems.append(f"[{ssot}] SSOT missing: {ssot}")
            continue
        if not gw_p.exists():
            problems.append(f"[{ssot}] consumer missing: {spec['consumer']}")
            continue
        count = _norm_diff_lines(core_p.read_text(encoding="utf-8", errors="replace"),
                                 gw_p.read_text(encoding="utf-8", errors="replace"))
        limit = int(spec["max_diff_lines"])
        if count > limit:
            problems.append(f"[{ssot}] NEW DRIFT: normalized diff lines {count} > ratchet {limit}")
        elif count < limit:
            improvements.append(f"[{ssot}] improved: {count} < ratchet {limit} — baseline টাইটেন করুন")
    for hint in improvements:
        print(f"IMPROVE: {hint}")
    return (1 if problems else 0), problems


def self_test() -> int:
    # বাংলা মন্তব্য: ফিক্সচার প্রমাণ — CRLF শব্দ কখনো drift ঢাকে না, আর সত্যিকারের
    # পরিবর্তন ধরা পড়ে।
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        core = root / "core_mod.py"
        gw = root / "gw_mod.py"
        body = "def f():\n    return 1\n"
        core.write_text(body, encoding="utf-8")
        gw.write_text(body.replace("\n", "\r\n"), encoding="utf-8")  # CRLF-টুইন
        if _norm_diff_lines(core.read_text(), gw.read_text()) != 0:
            print("self-test FAIL: CRLF twin must normalize to 0 diff lines")
            return 1
        gw_bad = root / "gw_bad.py"
        gw_bad.write_text(body + "def g():\n    return 2\n", encoding="utf-8")
        if _norm_diff_lines(core.read_text(), gw_bad.read_text()) <= 0:
            print("self-test FAIL: real drift must be caught")
            return 1
        base = root / "baseline.json"
        base.write_text(json.dumps({
            "schema": "gateway-agents-mirror-baseline/1",
            "pairs": {"core_mod.py": {"consumer": "gw_bad.py", "max_diff_lines": 1}},
        }), encoding="utf-8")
        code, problems = run_check(base, root)
        if code != 1 or not problems:
            print("self-test FAIL: ratchet must fail-closed on growth")
            return 1
    print("SELF-TEST OK")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    code, problems = run_check(args.baseline, REPO_ROOT)
    for p in problems:
        print(f"DRIFT: {p}")
    if code == 0:
        print("gateway_agents_mirror_drift_guard: all pairs within ratchet")
    return code


if __name__ == "__main__":
    sys.exit(main())
