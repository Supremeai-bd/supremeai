#!/usr/bin/env python3
"""লেবেল-অক্ষের invariant guard (#2049) — পরস্পরবিরোধী লেবেল ধরা।

বাংলা মন্তব্য
=============
আগে লেবেল-নীতি prefix-প্যাটার্নে যাচাই হতো, আর তাতে **পরস্পরবিরোধী লেবেলও বৈধ**
হয়ে যেত: `has-pr` + `status:unclaimed` (৮টি লাইভ ইস্যু), `P1-high` + `P2-medium`,
`queue:needs-fix` + `hold:needs-fix`। কোথাও লেখা ছিল না "কোন লেবেল কোনটার সাথে
থাকতে পারবে না" — এই স্ক্রিপ্ট সেই ঘোষণা (`config/labels.yml`-এর `axes`) পড়ে
সত্যিই মাপে।

তিনটি মোড
---------
  --check     (default)  লাইভ GitHub-এ মাপে; লঙ্ঘন থাকলে exit 1। **কিছু বদলায় না।**
  --offline   নেটওয়ার্ক ছাড়া; `--fixture file.json` থেকে ইস্যু পড়ে (CI-তে hermetic)
  --self-test SSOT-এর প্রতিটি অক্ষ/নিয়মের জন্য নিজস্ব কেস — guard-এর নিজের পরীক্ষা

নীতি
----
* **dry-run default**: guard কখনো লেবেল লেখে না। মাইগ্রেশন আলাদা, রিভিউসহ।
* **exit 1 = লঙ্ঘন আছে** (এটাই গেট), exit 2 = guard নিজে চলতে পারেনি (API/SSOT)।
  এই দুটো কখনো মেশানো হয় না — অন্যথায় "API ডাউন" আর "নীতি ভাঙা" একই রঙ দেখাত।
* `--max-violations` না দিলে যেকোনো একটি লঙ্ঘনেই fail (আজকের বাস্তবতা: ০)।

Usage:
    python3 scripts/ci/label_invariant_guard.py --check
    python3 scripts/ci/label_invariant_guard.py --offline --fixture issues.json
    python3 scripts/ci/label_invariant_guard.py --self-test
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess  # nosec B404 - static list-argv gh invocation only
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SSOT = REPO_ROOT / "config" / "labels.yml"
DEFAULT_REPO = "Supremeai-bd/supremeai"


@dataclass
class Violation:
    """বাংলা: একটি মাপা লঙ্ঘন — কোন ইস্যুতে, কোন অক্ষে, কোন নিয়মে, কোন লেবেল।

    `kind` দুটো আলাদা জিনিস আলাদা রাখে, কারণ এদের সমাধান আলাদা:
      * `conflict` — দুই লেবেল পরস্পরবিরোধী (তথ্যটাই মিথ্যা)। এটাই গেট আটকাবে।
      * `missing`  — অক্ষে কোনো লেবেলই নেই (তথ্য অসম্পূর্ণ)। পুরো backlog-এ শতাধিক,
                     তাই গণনা হয় ও হয়তো দেখানো হয়, কিন্তু গেটের রঙ বদলায় না।
    """

    number: int
    axis: str
    rule: str
    labels: list[str]
    message: str
    kind: str = "conflict"

    def as_line(self) -> str:
        joined = ", ".join(f"`{name}`" for name in self.labels)
        return f"#{self.number} [{self.kind}/{self.axis}/{self.rule}] {joined} — {self.message}"


@dataclass
class Policy:
    """বাংলা: SSOT থেকে তৈরি মাপার-নীতি (labels.yml-ই একমাত্র সত্য)।"""

    axes: dict[str, dict] = field(default_factory=dict)
    label_axis: dict[str, str] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)
    value_labels: list[tuple[str, str, re.Pattern]] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path = SSOT) -> "Policy":
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        policy = cls(axes=data["axes"], aliases=dict(data.get("aliases") or {}))
        for entry in data["labels"]:
            policy.label_axis[entry["name"]] = entry["axis"]
            if entry.get("value"):
                policy.value_labels.append((entry["name"], entry["axis"], re.compile(entry["value_pattern"])))
        return policy

    def canonical(self, name: str) -> str:
        """বাংলা: alias হলে ক্যাননে; case-insensitive (GitHub-ও তাই)।"""
        folded = name.casefold()
        for source, target in self.aliases.items():
            if source.casefold() == folded:
                return target
        for declared in self.label_axis:
            if declared.casefold() == folded:
                return declared
        return name

    def axis_of(self, name: str) -> str | None:
        canonical = self.canonical(name)
        if canonical in self.label_axis:
            return self.label_axis[canonical]
        for pattern_name, axis, pattern in self.value_labels:
            if pattern.fullmatch(canonical):
                return axis
        return None

    def members_of(self, axis: str, labels: list[str]) -> list[str]:
        return sorted(name for name in labels if self.axis_of(name) == axis)


def evaluate(policy: Policy, number: int, labels: list[str]) -> list[Violation]:
    """বাংলা: একটি ইস্যুর লেবেল-সেট → লঙ্ঘনের তালিকা।

    এখানে তিন শ্রেণির নিয়ম, তিনটিই SSOT থেকে:
      ১. `exactly_one` — অক্ষে ঠিক একটি মান থাকতে হবে (ledger বাদে)
      ২. `invariants`  — "X থাকলে Y নিষিদ্ধ" (আজকের ৮টি has-pr+unclaimed)
      ৩. alias-দ্বৈত  — একই অর্থের দুই নাম একসাথে থাকা (queue:*/hold:*)
    """
    canonical = [policy.canonical(name) for name in labels]
    present = sorted(set(canonical))
    out: list[Violation] = []

    # বাংলা: ledger ইস্যু কেউ claim করে না — তাই claim-অক্ষের exactly_one তার উপর
    # প্রযোজ্য নয়। এই ব্যতিক্রমটা নিয়মের অংশ, লুকানো ছাড় নয়।
    is_ledger = "type:ledger" in present

    for axis_name, axis in policy.axes.items():
        members = policy.members_of(axis_name, present)
        limit = 1 if axis.get("exactly_one") else None
        if axis_name == "claim" and is_ledger:
            limit = None
        if limit and len(members) > 1:
            out.append(Violation(number, axis_name, "exactly_one", members,
                                 f"এই অক্ষে ঠিক {limit}টি মান থাকবে, এখন {len(members)}টি"))
        if limit and not members:
            # বাংলা: `pr_state`-এ দুটোই অনুপস্থিত থাকা আজ বৈধ (২টি লাইভ) — তাই সেখানে
            # missing মাপি না, নইলে গেট প্রথম দিনেই মিথ্যা লাল দেখাত। `kind`-ও বাদ,
            # কারণ type:ledger ইস্যু কেউ claim-ই করে না।
            out.append(Violation(number, axis_name, "exactly_one", [],
                                 "এই অক্ষে কোনো মান নেই (ঠিক একটি দরকার)", kind="missing"))
        for invariant in axis.get("invariants") or []:
            when = invariant.get("when") or "*"
            if when == "*":
                triggered = True
            else:
                triggered = policy.canonical(when) in present
            if not triggered:
                continue
            forbidden = [policy.canonical(name) for name in invariant.get("forbid") or []]
            hit = sorted(set(forbidden) & set(present))
            if hit:
                out.append(Violation(number, axis_name, invariant["id"], hit,
                                     " ".join(invariant["message"].split())))

    # বাংলা: alias-দ্বৈত — retired নাম আর তার উত্তরসূরি একসাথে থাকা মানে একই তথ্য
    # দুইবার, আর কোনটা "সত্য" তা নির্ভর করে কোন টুল আগে দেখল তার উপর।
    for source, target in policy.aliases.items():
        if source.casefold() == target.casefold():
            continue
        if any(name.casefold() == source.casefold() for name in labels) and target in present:
            out.append(Violation(number, policy.axis_of(target) or "alias", "alias-duplicate",
                                 [source, target], f"`{source}` আর `{target}` একই অর্থ — ক্যানন একটি রাখুন"))
    return out


def fetch_open_items(repo: str) -> list[dict]:
    """বাংলা: লাইভ খোলা ইস্যু+PR — সম্পূর্ণ paginated (stale cache নয়)।"""
    # বাংলা: `--slurp` এই gh-সংস্করণে নেই (gh_label_ensure-এ আছে ধরে নেওয়া হয়েছিল)।
    # তাই pagination নিজে করি — প্রতিটি পেজ আলাদা JSON লাইন হিসেবে পড়ে।
    cmd = ["gh", "api", "--paginate", f"repos/{repo}/issues?state=open&per_page=100"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)  # nosec B603
    if result.returncode != 0:
        raise RuntimeError(f"gh api failed: {result.stderr.strip()[:300]}")
    items: list[dict] = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        parsed = json.loads(line)
        items.extend(parsed if isinstance(parsed, list) else [parsed])
    return [
        {"number": item["number"], "labels": [label["name"] for label in item.get("labels") or []]}
        for item in items
        if isinstance(item, dict) and "number" in item
    ]


def run_self_test(policy: Policy) -> int:
    """বাংলা: guard-এর নিজের পরীক্ষা — প্রতিটি নিয়মের জন্য একটি জানা-উত্তর কেস।

    বাংলা: গার্ড নিজে ভাঙা থাকলে সে সব কিছু "সবুজ" দেখাবে; তাই প্রতিটি নিয়ম
    আলাদা করে জাগানো হয় (rule-প্রতি এক কেস), আর একটি সুস্থ কেস যাচাই করে যে
    লঙ্ঘনহীন সেটে ভুল করে চিৎকার করে না।
    """
    # বাংলা: প্রত্যাশা = (kind, rule) জোড়া — কারণ একই `exactly_one` নিয়মই
    # কখনো পরস্পরবিরোধিতা (দুই মান) আর কখনো অসম্পূর্ণতা (শূন্য মান) বোঝায়।
    cases: list[tuple[str, list[str], set[tuple[str, str]]]] = [
        ("clean", ["status:claimed", "has-pr", "P1-high", "type:bug"], set()),
        ("has-pr+unclaimed", ["has-pr", "status:unclaimed", "P1-high", "type:bug"],
         {("conflict", "has-pr-implies-not-unclaimed")}),
        ("two-claims", ["status:claimed", "status:unclaimed", "no-pr", "P1-high", "type:bug"],
         {("conflict", "exactly_one")}),
        ("no-claim", ["no-pr", "P1-high", "type:bug"], {("missing", "exactly_one")}),
        ("two-priorities", ["status:claimed", "no-pr", "P1-high", "P2-medium", "type:bug"],
         {("conflict", "exactly_one")}),
        ("legacy-priority-alias", ["status:claimed", "no-pr", "P1-major", "P2-medium", "type:bug"],
         {("conflict", "alias-duplicate"), ("conflict", "exactly_one")}),
        ("alias-duplicate", ["status:claimed", "no-pr", "P1-high", "queue:needs-fix", "hold:needs-fix", "type:bug"],
         {("conflict", "alias-duplicate")}),
        # বাংলা: ledger ইস্যু claim থেকে মুক্ত, কিন্তু priority/kind তো লাগবেই —
        # এই কেসটাই self-test-এর উদ্দেশ্য (আগে ভুল প্রত্যাশা লিখেছিলাম)।
        ("ledger-exempt", ["type:ledger", "P3-low"], set()),
        ("ledger-still-needs-priority", ["type:ledger"], {("missing", "exactly_one")}),
        ("two-kinds", ["status:claimed", "no-pr", "P1-high", "type:bug", "type:security"],
         {("conflict", "exactly_one")}),
        ("retired-name-used", ["status:claimed", "no-pr", "P1-high", "type:bug", "P1-major"],
         {("conflict", "alias-duplicate")}),
    ]
    failures = 0
    for name, labels, expected in cases:
        got = {(violation.kind, violation.rule) for violation in evaluate(policy, 1, labels)}
        if got != expected:
            failures += 1
            print(f"❌ {name}: expected {sorted(expected) or 'no violation'}, got {sorted(got) or 'none'}", file=sys.stderr)
    total = len(cases)
    if failures:
        print(f"❌ self-test: {failures}/{total} cases wrong", file=sys.stderr)
        return 1
    print(f"✅ self-test: {total}/{total} invariant cases behave as declared")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check live issues for contradictory labels (#2049)")
    parser.add_argument("--check", action="store_true", help="live check (default)")
    parser.add_argument("--offline", action="store_true", help="read items from --fixture instead of GitHub")
    parser.add_argument("--fixture", type=Path, help="JSON list of {number, labels} for --offline")
    parser.add_argument("--self-test", action="store_true", help="verify the guard itself against known cases")
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--json", type=Path, help="write the full report here")
    parser.add_argument("--max-violations", type=int, default=0,
                        help="allowed *conflicts* before exit 1 (default 0 — contradictions block)")
    parser.add_argument("--max-missing", type=int, default=10_000,
                        help="allowed *missing-axis* findings before exit 1 (default: report only)")
    parser.add_argument("--strict", action="store_true", help="also fail on missing axes (max-missing=0)")
    args = parser.parse_args(argv)

    try:
        policy = Policy.load()
    except (OSError, KeyError, yaml.YAMLError) as exc:
        print(f"❌ cannot read SSOT {SSOT.name}: {exc}", file=sys.stderr)
        return 2

    if args.self_test:
        return run_self_test(policy)

    try:
        if args.offline:
            if not args.fixture:
                print("❌ --offline needs --fixture", file=sys.stderr)
                return 2
            items = json.loads(args.fixture.read_text(encoding="utf-8"))
        else:
            items = fetch_open_items(args.repo)
    except (RuntimeError, OSError, json.JSONDecodeError) as exc:
        # বাংলা: guard চলতে পারেনি — এটা exit 2, নীতিভঙ্গের exit 1 নয়।
        print(f"❌ cannot read issues: {exc}", file=sys.stderr)
        return 2

    violations: list[Violation] = []
    for item in items:
        violations.extend(evaluate(policy, int(item["number"]), list(item.get("labels") or [])))
    violations.sort(key=lambda violation: (violation.axis, violation.rule, violation.number))

    if args.json:
        args.json.write_text(json.dumps({
            "checked": len(items),
            "violations": [
                {"number": v.number, "kind": v.kind, "axis": v.axis, "rule": v.rule,
                 "labels": v.labels, "message": v.message}
                for v in violations
            ],
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    conflicts = [v for v in violations if v.kind == "conflict"]
    missing = [v for v in violations if v.kind == "missing"]
    print(
        f"লেবেল-অক্ষ guard: {len(items)}টি খোলা আইটেম — "
        f"**{len(conflicts)}টি পরস্পরবিরোধী**, {len(missing)}টি অসম্পূর্ণ (অক্ষে লেবেল নেই)"
    )
    for violation in conflicts:
        print(f"  · {violation.as_line()}")
    if missing:
        by_axis: dict[str, int] = {}
        for violation in missing:
            by_axis[violation.axis] = by_axis.get(violation.axis, 0) + 1
        summary = ", ".join(f"{axis}={count}" for axis, count in sorted(by_axis.items()))
        print(f"  · অসম্পূর্ণ ({summary}) — বিস্তারিত: --json <path>")

    max_missing = 0 if args.strict else args.max_missing
    if len(conflicts) > args.max_violations or len(missing) > max_missing:
        print(
            f"❌ {len(conflicts)} conflict(s) (allowed {args.max_violations}), "
            f"{len(missing)} missing (allowed {max_missing}). নীতি বদলাবেন না; "
            "ডেটা ঠিক করুন (migration) বা SSOT-এ সিদ্ধান্ত লিখুন।",
            file=sys.stderr,
        )
        return 1
    print("✅ no contradictory labels beyond the declared allowance")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
