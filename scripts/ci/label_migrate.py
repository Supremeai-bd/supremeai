#!/usr/bin/env python3
"""লেবেল মাইগ্রেশন (#2049) — পরস্পরবিরোধী লেবেল ঠিক করা, **রিভিউসহ, ডিফল্টে dry-run**।

বাংলা মন্তব্য
=============
guard মাপে (`label_invariant_guard.py`), এই স্ক্রিপ্ট ঠিক করে। কিন্তু দুটো আলাদা,
কারণ একটা লেবেল বদলানো অপরিবর্তনীয় সিদ্ধান্ত — আর "নীরবে ঠিক করে দেওয়া" ঠিক
ততটাই খারাপ যতটা "নীরবে ভুল লেবেল রাখা"। তাই:

  * ডিফল্ট **dry-run**: কী বদলাবে তা ছাপে, কিছু লেখে না।
  * `--apply` ছাড়া একটি লেবেলও বদলায় না।
  * প্রতিটি পরিবর্তনের `reason` আর `evidence` বাধ্যতামূলক — পরে কেউ জিজ্ঞেস করলে
    "কেন" লেখা থাকবে।
  * `--only <rule>` দিয়ে শ্রেণি ধরে ধরে চালানো যায় (alias-duplicate আগে, তারপর claim)।

শ্রেণি (rule) → সমাধান
-----------------------
  alias-duplicate  দুই নামের একটাই থাকবে — **retired নামটা সরবে**, ক্যানন থাকবে।
                   (SSOT-এ `replaces` যে বলছে, ঠিক সেটাই।)
  has-pr-implies-not-unclaimed
                   `has-pr` থাকলে → `status:claimed` (PR মানে কেউ কাজ করছে)।
                   `status:unclaimed` সরবে। **assignee যোগ করা হবে না** — এজেন্ট
                   assignee সেট করে না, আর মিথ্যা assignee তো আরও খারাপ।

নীতি: NEVER deletes a `human` label, never touches anything outside the rule's
scope, and never claims/closes an issue.

Usage:
    python3 scripts/ci/label_migrate.py                       # dry-run: সব
    python3 scripts/ci/label_migrate.py --only alias-duplicate --apply
    python3 scripts/ci/label_migrate.py --json plan.json
"""

from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404 - static list-argv gh invocation only
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))

from label_invariant_guard import DEFAULT_REPO, Policy, evaluate  # noqa: E402

DEFAULT_REASONS = {
    "alias-duplicate": "একই অর্থে দুই লেবেল — SSOT-এর `replaces` অনুযায়ী ক্যানন রাখা, অবসরপ্রাপ্ত নাম সরানো",
    "has-pr-implies-not-unclaimed": "PR থাকা মানে কেউ কাজ করছে; `status:unclaimed` তথ্যটাই মিথ্যা",
}


@dataclass
class Change:
    """বাংলা: একটি ইস্যুতে একটি লেবেল বদল — কেন, তার প্রমাণসহ।"""

    number: int
    rule: str
    remove: list[str]
    add: list[str]
    reason: str

    def as_dict(self) -> dict:
        return {"number": self.number, "rule": self.rule, "remove": self.remove,
                "add": self.add, "reason": self.reason}


def plan_changes(policy: Policy, items: list[dict], *, only: str | None = None) -> list[Change]:
    """বাংলা: লঙ্ঘন → পরিবর্তনের তালিকা। এখানে কোনো নেটওয়ার্ক কল নেই (বিশুদ্ধ)।"""
    changes: list[Change] = []
    for item in items:
        number = int(item["number"])
        labels = list(item.get("labels") or [])
        present = {policy.canonical(name) for name in labels}
        for violation in evaluate(policy, number, labels):
            if violation.kind != "conflict":
                continue
            if only and violation.rule != only:
                continue
            if violation.rule == "alias-duplicate":
                # বাংলা: কোনটা রাখি? `replaces` যাকে বলছে সেটাই ক্যানন।
                source, target = violation.labels[0], violation.labels[1]
                for alias_source, alias_target in policy.aliases.items():
                    if alias_target == target and alias_source.casefold() == source.casefold():
                        source, target = alias_source, alias_target
                        break
                if target not in present:
                    # বাংলা: ক্যাননই অনুপস্থিত — তখনই কেবল যোগ করি, নইলে তথ্য হারাবে।
                    changes.append(Change(number, violation.rule, [source], [target],
                                          DEFAULT_REASONS["alias-duplicate"]))
                else:
                    changes.append(Change(number, violation.rule, [source], [],
                                          DEFAULT_REASONS["alias-duplicate"]))
                continue
            if violation.rule == "has-pr-implies-not-unclaimed":
                # বাংলা: `has-pr` থাকলে claim-অক্ষের সত্য হলো "কেউ কাজ করছে" — কিন্তু
                # সে কি claimed নাকি in-progress? PR খোলা থাকা মানে কাজ চলছে বা শেষ;
                # `status:claimed` সবচেয়ে কম দাবি করে, তাই সেটাই বেছে নিই।
                changes.append(Change(number, violation.rule, ["status:unclaimed"], ["status:claimed"],
                                      DEFAULT_REASONS["has-pr-implies-not-unclaimed"]))
                continue
            # বাংলা: অন্য কোনো exactly_one (দুই priority ইত্যাদি) — **স্বয়ংক্রিয় নয়**।
            # কোনটা "সঠিক" তা ডেটা দেখে মানুষ ঠিক করবে; guard ধরবে, স্ক্রিপ্ট অনুমান করবে না।
            changes.append(Change(number, violation.rule, [], [],
                                  "MANUAL: কোন লেবেলটা আসল তা ডেটা ছাড়া অনুমান করা যায় না"))
    return changes


def read_items(repo: str) -> list[dict]:
    cmd = ["gh", "api", "--paginate", f"repos/{repo}/issues?state=open&per_page=100"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)  # nosec B603
    if result.returncode != 0:
        raise RuntimeError(f"gh api failed: {result.stderr.strip()[:300]}")
    items: list[dict] = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        parsed = json.loads(line)
        for item in parsed if isinstance(parsed, list) else [parsed]:
            if isinstance(item, dict) and "number" in item:
                items.append({"number": item["number"],
                              "labels": [label["name"] for label in item.get("labels") or []]})
    return items


def apply_change(change: Change, repo: str) -> None:
    """বাংলা: একটি পরিবর্তন লেখা — আগে যোগ, তারপর সরানো।

    ক্রম ইচ্ছাকৃত: যোগ আগে হলে কোনো মুহূর্তে "শূন্য লেবেল" অবস্থা তৈরি হয় না, আর
    সরানোর ধাপ ব্যর্থ হলেও ইস্যু অসম্পূর্ণ তথ্যে আটকে থাকে না (fail-closed টাই ভালো)।
    """
    for name in change.add:
        result = subprocess.run(  # nosec B603
            ["gh", "api", "-X", "POST", f"repos/{repo}/issues/{change.number}/labels",
             "-f", f"labels[]={name}"],
            capture_output=True, text=True, timeout=60, check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"add {name} to #{change.number} failed: {result.stderr.strip()[:200]}")
    for name in change.remove:
        result = subprocess.run(  # nosec B603
            ["gh", "api", "-X", "DELETE",
             f"repos/{repo}/issues/{change.number}/labels/{quote(name, safe='')}"],
            capture_output=True, text=True, timeout=60, check=False,
        )
        # বাংলা: 404 = লেবেলটা ছিলই না — কাজ হয়ে গেছে, ব্যর্থতা নয়।
        if result.returncode != 0 and "404" not in (result.stderr or ""):
            raise RuntimeError(f"remove {name} from #{change.number} failed: {result.stderr.strip()[:200]}")


def run_self_test() -> int:
    """বাংলা: নেটওয়ার্ক ছাড়া পরিকল্পনার তিনটি দাবি প্রমাণ — CI-তে এটাই চলে।

      ১. পরিকল্পনা **fixpoint**: প্রয়োগের পর আর কোনো conflict থাকে না।
      ২. **Idempotent**: ইতিমধ্যে ঠিক করা সেটে পরিকল্পনা খালি (দ্বিতীয় রান নিরাপদ)।
      ৩. retired নাম কখনো *যোগ* হয় না — কেবল সরে, আর ক্যানন থাকে।
    """
    policy = Policy.load()
    broken = [{"number": 1, "labels": ["has-pr", "status:unclaimed", "P1-major", "P1-high", "type:bug"]}]
    changes = plan_changes(policy, broken)
    updated = set(broken[0]["labels"])
    for change in changes:
        updated -= set(change.remove)
        updated |= set(change.add)
    remaining = [v for v in evaluate(policy, 1, sorted(updated)) if v.kind == "conflict"]
    failures = []
    if remaining:
        failures.append(f"not a fixpoint: {[v.as_line() for v in remaining]}")
    if plan_changes(policy, [{"number": 1, "labels": sorted(updated)}]):
        failures.append("second run still proposes changes (not idempotent)")
    added = {name for change in changes for name in change.add}
    if "P1-major" in added:
        failures.append("a retired name was added instead of removed")
    if not all(change.reason for change in changes):
        failures.append("a change carries no reason")
    if failures:
        for failure in failures:
            print(f"❌ {failure}", file=sys.stderr)
        return 1
    print(f"✅ label_migrate self-test: {len(changes)} change(s) form a reasoned fixpoint")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate contradictory labels (#2049) — dry-run by default")
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    parser.add_argument("--only", help="limit to one rule (alias-duplicate, has-pr-implies-not-unclaimed, …)")
    parser.add_argument("--json", type=Path, help="write the plan here")
    parser.add_argument("--self-test", action="store_true",
                        help="hermetic: prove the plan is a fixpoint and idempotent (no network)")
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    try:
        policy = Policy.load()
        items = read_items(args.repo)
    except Exception as exc:  # noqa: BLE001 - CLI boundary: one honest message beats a traceback
        print(f"❌ {exc}", file=sys.stderr)
        return 2

    changes = [change for change in plan_changes(policy, items, only=args.only)]
    automatic = [change for change in changes if change.add or change.remove]
    manual = [change for change in changes if not change.add and not change.remove]

    print(f"{'APPLY' if args.apply else 'DRY-RUN'}: {len(automatic)}টি স্বয়ংক্রিয়, {len(manual)}টি মানুষের সিদ্ধান্ত")
    for change in automatic:
        action = []
        if change.remove:
            action.append("− " + ", ".join(change.remove))
        if change.add:
            action.append("+ " + ", ".join(change.add))
        print(f"  · #{change.number} [{' '.join(action)}] — {change.reason}")
    for change in manual:
        print(f"  · #{change.number} MANUAL ({change.rule}) — {change.reason}")

    if args.json:
        args.json.write_text(json.dumps([change.as_dict() for change in changes], ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")

    if not args.apply:
        print("কিছুই লেখা হয়নি (dry-run). লিখতে: --apply")
        return 0
    failures = 0
    for change in automatic:
        try:
            apply_change(change, args.repo)
        except RuntimeError as exc:
            failures += 1
            print(f"❌ {exc}", file=sys.stderr)
    if failures:
        print(f"❌ {failures}টি পরিবর্তন ব্যর্থ — বাকিগুলো হয়েছে; আবার চালালে idempotent হবে", file=sys.stderr)
        return 1
    print(f"✅ {len(automatic)}টি পরিবর্তন লেখা হয়েছে")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
