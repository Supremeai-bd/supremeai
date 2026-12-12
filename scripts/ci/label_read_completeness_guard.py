#!/usr/bin/env python3
"""লেবেল-পাঠের সম্পূর্ণতা (#2049) — "ক্যানন পড়ো, retired ভুলে যাও" এই রোগের গার্ড।

বাংলা: কেন এই গার্ড
====================
SSOT-এ একই অর্থের দুটো নাম থাকলে (ক্যানন + retired alias) সবচেয়ে বিপজ্জনক বাগটা
কোডে নয়, **workflow-এর `if:` শর্তে** ঘটে:

    contains(github.event.pull_request.labels.*.name, 'hold:owner-review')

লেখার পথ ঠিকই ক্যানন লেখে, কিন্তু ফিল্ডে পুরনো নাম থাকা একটা PR তখন আর hold মানে না —
owner review ছাড়াই landing-eligible হয়ে যায়। হাতে বসানো লেবেলেও একই ঘটে
(#2067-এ কেউ লেবেল-তালিকা থেকে পুরনো নামটা বেছে নিয়েছিলেন)।

একই ফাইলে একবার `queue:needs-owner-review` ধরা হচ্ছিল আর আট লাইন পরেই ধরা হচ্ছিল না —
সেটাই প্রমাণ যে "সবাই মনে রাখবে" ভরসা করা যায় না। তাই:

  * SSOT থেকে প্রতিটি retired queue-নাম নাও;
  * `.github/workflows/*.yml`-এ যেখানে hold-শর্ত আছে (অর্থাৎ ক্যানন ভাইব্রেট),
    সেখানে retired ভাইব্রেটও থাকতেই হবে;
  * লেখা/পরিচয়ের জায়গায় retired নাম **নিষিদ্ধ** (নতুন করে বসানো যাবে না)।

Usage:
    python3 scripts/ci/label_read_completeness_guard.py --check
    python3 scripts/ci/label_read_completeness_guard.py --self-test
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from label_invariant_guard import SSOT, Policy  # noqa: E402

WORKFLOWS = Path(".github/workflows")
# বাংলা: যে প্যাটার্নগুলো "এই লেবেলটা আছে কি?" জিজ্ঞেস করে — এখানেই অন্ধত্বের ঝুঁকি।
PROBE_PATTERNS = (
    r"contains\(\s*github\.event\.pull_request\.labels\.\*\.name\s*,\s*'([^']+)'",
    r'contains\(\s*github\.event\.pull_request\.labels\.\*\.name\s*,\s*"([^"]+)"',
    r'\.name\s*!=\s*"([^"]+)"',
    r"\.name\s*!=\s*'([^']+)'",
    r'\.name\s*==\s*"([^"]+)"',
)
# বাংলা: ইচ্ছাকৃতভাবে "শুধু ক্যানন" চাওয়া যায় — কিন্তু চুপিচুপি নয়, ঘোষণা করে।
# ফরম্যাট: `label-read-exempt: hold:owner-review কারণ…`
EXEMPT_MARKER = "label-read-exempt:"


def probes(text: str) -> set[str]:
    """বাংলা: একটি ফাইলে bare-name হিসেবে জিজ্ঞেস করা সব লেবেল-নাম।"""
    found: set[str] = set()
    for pattern in PROBE_PATTERNS:
        for match in re.finditer(pattern, text):
            name = match.group(1)
            if name.startswith(("hold:", "queue:")) or name in {"queue:blocked"}:
                found.add(name)
    return found


def find_gaps(policy: Policy, workflows: Path = WORKFLOWS) -> list[str]:
    """বাংলা: যেখানে ক্যানন-ভাইব্রেট জিজ্ঞেস করা হয় কিন্তু retired-ভাইব্রেট নয়।

    প্রতিটি লাইন আলাদা করে দেখি, কারণ GitHub Actions-এর `if:` এক-লাইনেই পুরো শর্ত;
    তাই ওই লাইনে ভাইব্রেটটা উপস্থিত থাকলেই যথেষ্ট (লাইনের বাইরের প্রসঙ্গ নয়)।
    """
    gaps: list[str] = []
    for retired in sorted(policy.retired_names("queue")):
        canon = policy.canonical(retired)
        for wf in sorted(workflows.glob("*.yml")):
            text = wf.read_text(encoding="utf-8")
            if canon not in text:
                continue  # বাংলা: এই ফাইলে ক্যাননটাই দেখা হয় না — কিছু ভুলছে না।
            lines = text.splitlines()
            for index, line in enumerate(lines):
                asked = probes(line)
                # বাংলা: ছাড়ের ঘোষণা একই লাইনে বা ঠিক আগের লাইনে থাকতে পারে — YAML-এ
                # বড় `if:` একাধিক লাইনে লেখা হয়, আর মন্তব্য ওই ব্লকের উপরে বসে।
                nearby = EXEMPT_MARKER in line or (index and EXEMPT_MARKER in lines[index - 1])
                if canon in asked and retired not in asked and not nearby:
                    gaps.append(f"{wf.name}:{index + 1} reads {canon!r} but not its retired twin {retired!r}")
    return gaps


def find_writes_of_retired(policy: Policy, workflows: Path = WORKFLOWS) -> list[str]:
    """বাংলা: workflow যদি retired নাম **লেখে** (add/remove-label), সেটা নতুন করে বসানোর ঝুঁকি।

    পড়া ঠিক, লেখা নয়: retired নাম আর নতুন করে কারও গায়ে পরানো উচিত নয়, কারণ তাহলে
    লেবেল-তালিকায় ডুপ্লিকেট আবার জীবন্ত হয়ে ওঠে (এবং কেউ হাতে সেটাই বেছে নেয়)।
    """
    problems: list[str] = []
    retired = policy.retired_names("queue")
    for wf in sorted(workflows.glob("*.yml")):
        for line_no, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1):
            if "--add-label" in line or "add_label(" in line:
                for name in retired:
                    if name in line and "--remove-label" not in line:
                        problems.append(f"{wf.name}:{line_no} adds retired label {name!r} (write the canon)")
    return problems


def run_self_test(policy: Policy) -> int:
    """বাংলা: নেটওয়ার্ক ছাড়া গার্ডের নিজের যুক্তি প্রমাণ।

    label-writer-scan: self-test-builder — (#2110) এই ফাংশনের ভেতরে একটি নকল
    workflow লেখা হয়, যাতে `--add-label` **detection** যাচাই করা যায়; এখানে
    কোনো আসল লেবেল লেখা হয় না। ownership-table scan এই ঘোষণা পড়ে নিজেই যাচাই
    করে যে detection-প্যাটার্ন শুধু এই ফাংশনের ভেতরেই আছে (বাইরে থাকলে দাবিটা
    ব্যর্থ হয়ে ফাইলটি আবার violation হিসেবে ধরা পড়বে)।
    """
    import tempfile

    failures: list[str] = []
    retired = "queue:needs-owner-review"
    canon = policy.canonical(retired)
    # বাংলা: assert নয় — `python -O`-এ assert মুছে যায় আর self-test নীরবে সবুজ হতো (bandit B101)।
    if canon != "hold:owner-review":
        print(f"❌ retired {retired!r} resolves to {canon!r}, not 'hold:owner-review'", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        wf = Path(tmp) / "x.yml"
        # ১. ক্যানন আছে, retired নেই → ফাঁক ধরা পড়বে
        wf.write_text(f"if: contains(github.event.pull_request.labels.*.name, '{canon}')\n")
        if not find_gaps(policy, Path(tmp)):
            failures.append("blind reader (canon without retired twin) was not reported")
        # ২. দুটোই আছে → ফাঁক নেই (fixpoint/idempotent)
        wf.write_text(f"if: contains(github.event.pull_request.labels.*.name, '{canon}') || "
                      f"contains(github.event.pull_request.labels.*.name, '{retired}')\n")
        if find_gaps(policy, Path(tmp)):
            failures.append("a complete reader was reported as a gap")
        # ৩. ঘোষিত ছাড় → রিপোর্ট হয় না, কিন্তু ছাড় ছাড়া লাইনে হয়
        wf.write_text(f"# label-read-exempt: only the canon matters here\n"
                      f"if: contains(github.event.pull_request.labels.*.name, '{canon}')\n")
        if find_gaps(policy, Path(tmp)):
            failures.append("declared exemption was ignored")
        # ৪. retired নাম লেখা → ধরা পড়বে
        wf.write_text(f"run: gh pr edit 1 {'--add-label'} \"{retired}\"\n")
        if not find_writes_of_retired(policy, Path(tmp)):
            failures.append("writing a retired label was not reported")

    if failures:
        for failure in failures:
            print(f"❌ {failure}", file=sys.stderr)
        return 1
    print("✅ label_read_completeness self-test: gap, fixpoint, exemption and write-rejection all hold")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Every reader of a canonical hold label must also know its retired twin")
    parser.add_argument("--check", action="store_true", help="scan workflows (default)")
    parser.add_argument("--self-test", action="store_true", help="hermetic proof of the guard itself")
    parser.add_argument("--json", type=Path, help="write findings here")
    args = parser.parse_args(argv)

    try:
        policy = Policy.load(SSOT)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"❌ {exc}", file=sys.stderr)
        return 2

    if args.self_test:
        return run_self_test(policy)

    gaps = find_gaps(policy)
    writes = find_writes_of_retired(policy)
    findings = {"blind_readers": gaps, "retired_writes": writes}
    if args.json:
        import json
        args.json.write_text(json.dumps(findings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for gap in gaps:
        print(f"❌ {gap}", file=sys.stderr)
    for problem in writes:
        print(f"❌ {problem}", file=sys.stderr)
    if gaps or writes:
        print(f"❌ {len(gaps)} blind reader(s), {len(writes)} retired write(s) — "
              "একই অর্থের দুটো নাম থাকলে দুটোই পড়তে হবে, আর লেখা হবে কেবল ক্যাননে", file=sys.stderr)
        return 1
    print("✅ label read completeness: every canonical hold label is also read under its retired name")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
