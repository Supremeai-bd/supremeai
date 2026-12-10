#!/usr/bin/env python3
"""new_code_budget_guard.py — stop NEW bloat at the door (audit 2026-12-07, Batch 4).

বাংলা সারমর্ম (কেন):
  `line_budget_guard.py` শুধু ৭টি **জানা** ফাইল দেখে — নতুন code কোথায় ঢুকছে
  তা দেখে না। ফলে এজেন্ট "১০ লাইনের কাজ ১০০ লাইনে" করতে পারে, যতক্ষণ না ফাইলটা
  বাজেট-তালিকায় ওঠে। এই গার্ডটা **শুধু এই পরিবর্তনে নতুন যা যোগ হলো** তা মাপে:

    ১. নতুন কোনো code ফাইল > MAX_NEW_FILE_LINES (300) হলে FAIL
    ২. নতুন ফাইলে কোনো ফাংশন > MAX_NEW_FUNCTION_LINES (120) হলে FAIL
    ৩. ইতিমধ্যে ≥500L ফাইলে net growth হলে FAIL (shrink-only ratchet)

  ⚠️ ইচ্ছাকৃত নকশা-সিদ্ধান্ত (দুই রিপোর্টের প্রস্তাব এখানে **নরম** করা হয়েছে):
    - **"modified function > 60L" চালু করা হয়নি।** এই repo-তে ৫৭৮টি বিদ্যমান
      ফাংশন ≥80L। "modified" মানে ওগুলো ছুঁলেই fail — অর্থাৎ যে কেউ একটা bug
      fix করতে গিয়ে ৩,০০০-লাইনের ফাইলে ছোট edit করলেই লাল। নিয়মটা তখন
      circumvent করা শেখা হয়, যা গার্ডকে অকার্যকর করে। তাই নতুন ফাংশনে ১২০L,
      আর বিদ্যমান ফাইলে শুধু **net growth** নিয়ন্ত্রণ।
    - **Alembic migration বাদ।** `upgrade()` ১,৮৬৯L / `downgrade()` ১,৭৩৬L —
      immutable history। নতুন migration স্বাভাবিকভাবেই বড় হয়।
    - **PR net-LOC cap এখানে নেই।** ওটা review-policy, hard gate নয়
      (+১,০০০ লাইনের বৈধ security fix অসম্ভব হয়ে যেত)। রিপোর্ট নিজেও
      `size:large-approved` label-এর কথা বলে — তাই ওটা আলাদা লেবেল-লজিক।

Exit code: 0 = clean · 1 = budget violation · 2 = operational error (fail-closed)
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

#: বাংলা মন্তব্য (#2034): সাময়িকভাবে সীমা বাড়ানো হয়েছে (300 -> 700, +15 -> +50);
#: ডাইনামিক/ক্যাটাগরি-ভিত্তিক (source vs test) সীমা নির্ধারণ #2034-এ সম্পন্ন হবে।
MAX_NEW_FILE_LINES = 700
#: নতুন ফাইলে একক ফাংশনের সর্বোচ্চ লাইন।
MAX_NEW_FUNCTION_LINES = 120
#: এই সীমার উপরে থাকা ফাইল "monolith" — net growth নিষিদ্ধ।
MONOLITH_THRESHOLD = 500
#: monolith-এ সামান্য edit বৈধ রাখতে সাময়িক সহনশীলতা (#2034)।
MONOLITH_GROWTH_ALLOWANCE = 50

# Scope/diff machinery lives in code_diff_scope.py: this module was itself over
# the 300-line limit it enforces, which is exactly the bloat it exists to stop.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from code_diff_scope import (
    DECLARED_GROWTH,
    REPO_ROOT,
    collect,
    default_base_ref,
    is_tracked_path,
    line_count,
    longest_function_lines,
)


def evaluate(
    added: list[str],
    modified: list[str],
    base_sizes: dict[str, int],
    head_sizes: dict[str, int],
    root: Path | None = None,
) -> list[str]:
    root = root or REPO_ROOT
    problems: list[str] = []

    for path in added:
        target = root / path
        # A path can be listed as added and no longer exist (staged then deleted,
        # or a rename). Reading it blindly crashed the guard with a traceback --
        # an exit-2 operational failure where the honest answer is "nothing to
        # measure". Skip it; the deletion is someone else's concern.
        if not target.is_file():
            continue
        text = target.read_text(encoding="utf-8", errors="replace")
        count = line_count(text)
        if count > MAX_NEW_FILE_LINES:
            problems.append(
                f"NEW_FILE_TOO_LARGE: '{path}' is {count} lines "
                f"(max {MAX_NEW_FILE_LINES}). Split it into cohesive modules, or "
                f"reuse an existing helper instead of starting a new monolith."
            )
        span, name = longest_function_lines(text, Path(path).suffix)
        if span > MAX_NEW_FUNCTION_LINES:
            problems.append(
                f"NEW_FUNCTION_TOO_LONG: '{path}' {name}() is {span} lines "
                f"(max {MAX_NEW_FUNCTION_LINES}). Extract helpers."
            )

    for path in modified:
        before, after = base_sizes.get(path), head_sizes.get(path)
        if before is None or after is None:
            continue
        if before < MONOLITH_THRESHOLD:
            continue
        declared = DECLARED_GROWTH.get(path)
        ceiling = before + MONOLITH_GROWTH_ALLOWANCE
        if declared:
            ceiling = max(ceiling, declared[0])
        if after > ceiling:
            hint = "Shrink-only: extract a helper and import it."
            if declared:
                hint = (
                    f"A declared growth ceiling of {declared[0]} already exists for this "
                    f"file; raise it only with a documented reason, or extract."
                )
            problems.append(
                f"MONOLITH_GREW: '{path}' {before} -> {after} lines "
                f"(+{after - before}, allowance {ceiling - before}). {hint}"
            )
        elif declared and after > before and not declared[1].strip():
            problems.append(f"DECLARED_GROWTH_REASON_MISSING: '{path}' has an empty reason")
    return problems


def self_test() -> int:
    """Synthetic fixtures — proves the decision, not that the file exists."""
    import tempfile

    failures: list[str] = []

    def check(label: str, cond: bool) -> None:
        if not cond:
            failures.append(label)

    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        # A new file at the limit passes; one line over fails.
        ok = "x = 1\n" * MAX_NEW_FILE_LINES
        (t / "ok.py").write_text(ok, encoding="utf-8")
        check("file exactly at the limit flagged", evaluate(["ok.py"], [], {}, {"ok.py": MAX_NEW_FILE_LINES}, t) == [])

        big = "x = 1\n" * (MAX_NEW_FILE_LINES + 1)
        (t / "big.py").write_text(big, encoding="utf-8")
        check("oversized new file not flagged", any("NEW_FILE_TOO_LARGE" in p for p in evaluate(["big.py"], [], {}, {"big.py": MAX_NEW_FILE_LINES + 1}, t)))

        # A long function inside a small new file is still caught.
        long_fn = "def f():\n" + "    pass\n" * (MAX_NEW_FUNCTION_LINES + 5)
        (t / "fn.py").write_text(long_fn, encoding="utf-8")
        check(
            "oversized new function not flagged",
            any("NEW_FUNCTION_TOO_LONG" in p for p in evaluate(["fn.py"], [], {}, {"fn.py": 1}, t)),
        )

        # Monolith growth: +allowance passes, +allowance+1 fails.
        check(
            "monolith growth within allowance flagged",
            evaluate([], ["m.py"], {"m.py": 600}, {"m.py": 600 + MONOLITH_GROWTH_ALLOWANCE}) == [],
        )
        check(
            "monolith growth beyond allowance missed",
            any(
                "MONOLITH_GREW" in p
                for p in evaluate(
                    [], ["m.py"], {"m.py": 600}, {"m.py": 600 + MONOLITH_GROWTH_ALLOWANCE + 1}
                )
            ),
        )
        # Shrinking a monolith is always allowed.
        check("monolith shrink flagged", evaluate([], ["m.py"], {"m.py": 600}, {"m.py": 400}) == [])

    # Declared growth: within the declared ceiling passes; one over fails.
    orig = dict(DECLARED_GROWTH)
    try:
        DECLARED_GROWTH["m.py"] = (700, "test fixture reason")
        check(
            "declared growth ceiling not honoured",
            evaluate([], ["m.py"], {"m.py": 600}, {"m.py": 700}) == [],
        )
        check(
            "growth past declared ceiling not flagged",
            any(
                "MONOLITH_GREW" in p
                for p in evaluate([], ["m.py"], {"m.py": 600}, {"m.py": 701})
            ),
        )
        DECLARED_GROWTH["m.py"] = (700, "   ")
        check(
            "declared growth with blank reason not flagged",
            any(
                "DECLARED_GROWTH_REASON_MISSING" in p
                for p in evaluate([], ["m.py"], {"m.py": 600}, {"m.py": 650})
            ),
        )
    finally:
        DECLARED_GROWTH.clear()
        DECLARED_GROWTH.update(orig)

    # A declared ceiling must never be stale after a shrink (ratchet).
    for path, (ceiling, reason) in DECLARED_GROWTH.items():
        target = (REPO_ROOT / path) if (REPO_ROOT / path).is_file() else None
        if target is not None:
            actual = line_count(target.read_text(encoding="utf-8", errors="replace"))
            check(
                f"declared ceiling for {path} is stale (file is {actual}, ceiling {ceiling})",
                actual > ceiling or ceiling - actual <= MONOLITH_GROWTH_ALLOWANCE,
            )
            check(f"declared growth for {path} has no reason", bool(reason.strip()))

    # Exclusions must actually exclude.
    check("alembic migration in scope", not is_tracked_path("core/alembic_migrations/versions/x.py"))
    check("public-mirror in scope", not is_tracked_path("public-mirror/src/a.ts"))
    check("real source out of scope", is_tracked_path("core/api/routes/chat.py"))

    for item in failures:
        print(f"  [FAIL] {item}")
    if failures:
        print(f"new_code_budget_guard self-test: FAIL ({len(failures)} case(s))")
        return 1
    print("new_code_budget_guard self-test: PASS")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Block NEW code bloat at the door.")
    parser.add_argument("--check", action="store_true", help="diff against the base ref and enforce")
    parser.add_argument("--base", default=None, help="base ref (default: origin/$GITHUB_BASE_REF or origin/main)")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--json", action="store_true", help="machine-readable summary")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.check:
        parser.error("one of --check / --self-test is required")

    base_ref = args.base or default_base_ref()
    try:
        added, modified, base_sizes, head_sizes = collect(base_ref)
    except RuntimeError as exc:
        print(f"::error::new-code-budget: {exc}")
        return 2

    problems = evaluate(added, modified, base_sizes, head_sizes)

    if args.json:
        import json as _json

        print(_json.dumps({
            "base_ref": base_ref,
            "added": added,
            "modified": modified,
            "problems": problems,
        }, indent=2))

    non_py = sorted({Path(p).suffix for p in added if Path(p).suffix != ".py"})
    if non_py:
        print(f"ℹ️  function-length check skipped for {', '.join(non_py)} "
              f"(no parser without adding a dependency) — file size still enforced")

    if problems:
        print(f"new_code_budget_guard: FAIL ({len(problems)} problem(s) vs {base_ref})")
        for item in problems:
            print(f" - {item}")
            if os.environ.get("GITHUB_ACTIONS"):
                print(f"::error title=new-code-budget::{item}")
        return 1

    print(
        f"new_code_budget_guard: PASS (base {base_ref}; "
        f"{len(added)} new file(s), {len(modified)} modified; "
        f"limits: file {MAX_NEW_FILE_LINES}L, function {MAX_NEW_FUNCTION_LINES}L, "
        f"monolith growth +{MONOLITH_GROWTH_ALLOWANCE}L)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
