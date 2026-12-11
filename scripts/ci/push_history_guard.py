#!/usr/bin/env python3
"""Feature-ব্রাঞ্চে ইতিহাস-ধ্বংস আটকাও — force-push আর পুরোনো বেসের কমিট (#2080 §hook)।

বাংলা: কেন এই গার্ড
====================
`main`-এ non-fast-forward push আগেই আটকানো ছিল (`scripts/git/pre-push`), কিন্তু
**feature ব্রাঞ্চে কিছুই ছিল না**। ফলে ২০২৬-১২-১০-এ এই ঘটনাটা ঘটতে পেরেছিল:

    git reset --soft origin/main      # পুরোনো বেসে ট্রি টেনে নামাল
    git commit                        # অন্য এজেন্টের কাজ revert হয়ে গেল
    git push --force                  # কেউ টের পেল না

দুটো আলাদা বিপদ, দুটোই **নীরব**:

1. **Non-fast-forward push (force-push).** রিমোটে থাকা কমিট মুছে যায় — আর
   `--force-with-lease` ব্যবহার করলেও ভুল `expected` দিলে একই ক্ষতি।
2. **Stale-tree commit (reset-এর আসল ক্ষতি).** ব্রাঞ্চ `origin/main`-এর চেয়ে
   পিছিয়ে, কিন্তু তার উপর নতুন কমিট — push করলে `main`-এর নতুন কাজ **revert**
   হয়ে যায়, অথচ git-এর দৃষ্টিতে এটা বৈধ fast-forward। এখানেই আজকের দুর্ঘটনা।

কী করে
-------
`pre-push`-কে git stdin-এ চার-কলামের লাইন দেয় (`local_ref local_sha remote_ref
remote_sha`)। এই গার্ড stdin পড়ে প্রতিটি **feature** রেফের জন্য দুই প্রশ্ন করে:

  কী (1) `remote_sha` কি `local_sha`-এর ancestor? না হলে → force-push,
  কী (2) `origin/main` কি `local_sha`-এর ancestor? না হলে → stale tree।

দুটোই fail-closed, কিন্তু **বাইপাসযোগ্য** — `--allow-non-ff` / `--allow-stale`,
কারণ সত্যিকারের জরুরি মুহূর্তে গেটের পাশে একটা সৎ পথ থাকতে হয় (নিঃশব্দ বাইপাস নয়)।

`main`/`master` এখানে দেখা হয় না — ওটা আগের হুকের দায়িত্ব (double ownership নয়)।

Usage:
    git push                       # hook-এর মাধ্যমে, stdin থেকে
    echo "<ref line>" | python3 scripts/ci/push_history_guard.py
    python3 scripts/ci/push_history_guard.py --self-test
"""

from __future__ import annotations

import argparse
import subprocess  # nosec B404 - subprocess import for static list-argv git invocation only
import sys

PROTECTED = ("main", "master")
#: বাংলা: এই দুটো ছাড়া বাকি সব "feature" — ওগুলোতেই ইতিহাস রক্ষা করতে হবে।
SKIP_PREFIXES = ("refs/tags/",)


#: বাংলা: কোন রেপোতে রায় দিতে হবে। ডিফল্ট None = প্রসেসের cwd (hook-এর বাস্তব
#: অবস্থা, কারণ git hook ওই রেপোতেই চলে)। টেস্ট এখানে tmp রেপো ইনজেক্ট করে —
#: নইলে গার্ড **ভুল রেপো** দেখে রায় দিত (আর ঠিক সেখানেই টেস্টগুলো লাল হয়েছিল)।
REPO: str | None = None


def _git(*args: str) -> tuple[int, str]:
    cmd = ["git"]
    if REPO:
        cmd += ["-C", REPO]
    proc = subprocess.run(  # nosec B603 # nosec B607 - static list-argv git, shell=False; no user input in argv
        [*cmd, *args], capture_output=True, text=True, check=False
    )
    return proc.returncode, proc.stdout.strip()


def is_ancestor(older: str, newer: str) -> bool:
    """বাংলা: `older` কি `newer`-এর ancestor? জানা না গেলে fail-closed (False)।"""
    if not older or not newer or set(older) == {"0"} or set(newer) == {"0"}:
        return False
    code, _ = _git("merge-base", "--is-ancestor", older, newer)
    return code == 0


def parse_refs(stdin_text: str) -> list[tuple[str, str, str, str]]:
    """বাংলা: hook-এর stdin → [(local_ref, local_sha, remote_ref, remote_sha)]."""
    out: list[tuple[str, str, str, str]] = []
    for line in stdin_text.splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        local_ref, local_sha, remote_ref, remote_sha = parts
        out.append((local_ref, local_sha, remote_ref, remote_sha))
    return out


def judge_ref(
    ref: tuple[str, str, str, str],
    *,
    base: str = "origin/main",
    allow_non_ff: bool = False,
    allow_stale: bool = False,
) -> list[str]:
    """বাংলা: একটি রেফের জন্য হওয়া উচিত সমস্যার তালিকা (খালি = নিরাপদ)।"""
    _local_ref, local_sha, remote_ref, remote_sha = ref
    problems: list[str] = []
    if any(remote_ref.startswith(prefix) for prefix in SKIP_PREFIXES):
        return problems
    branch = remote_ref.removeprefix("refs/heads/")
    if branch in PROTECTED:
        # বাংলা: main/master-এর দায়িত্ব আগের হুকের — এখানে দ্বিতীয় মালিকানা নয়।
        return problems
    # নতুন ব্রাঞ্চ: রিমোটে কিছু নেই (সব শূন্য) — ধ্বংস করার কিছু নেই।
    new_branch = set(remote_sha) == {"0"}
    if not new_branch and not is_ancestor(remote_sha, local_sha) and not allow_non_ff:
        problems.append(
            f"NON-FAST-FORWARD: `{branch}`-এ force-push — রিমোটের কমিট ({remote_sha[:8]}) "
            "আপনার history-তে নেই, অর্থাৎ ওটা মুছে যাবে। কেউ ওই কমিটে নির্ভর করতে পারে।"
        )
    if not allow_stale and not is_ancestor(base, local_sha):
        problems.append(
            f"STALE-TREE: `{branch}` `{base}`-এর উপরে নেই — push করলে `{base}`-এর নতুন "
            "কাজ revert হয়ে যাবে (আজ ঠিক এভাবেই অন্য এজেন্টের কাজ হারিয়েছিল)। "
            "সমাধান: `git rebase origin/main` (নতুন কমিট যোগ হবে, মুছবে না)।"
        )
    return problems


def check(stdin_text: str, *, base: str = "origin/main", allow_non_ff: bool = False,
          allow_stale: bool = False) -> int:
    """বাংলা: সব রেফ যাচাই → 0 নিরাপদ, 1 সমস্যা আছে (fail-closed)।"""
    refs = parse_refs(stdin_text)
    if not refs:
        print("[push-history-guard] কোনো ref পাইনি (stdin খালি) — যাচাই করার কিছু নেই", file=sys.stderr)
        return 0
    failed = 0
    for ref in refs:
        branch = ref[2].removeprefix("refs/heads/")
        problems = judge_ref(ref, base=base, allow_non_ff=allow_non_ff, allow_stale=allow_stale)
        if problems:
            failed += 1
            for problem in problems:
                print(f"❌ [{branch}] {problem}", file=sys.stderr)
        else:
            print(f"  ✅ {branch}: fast-forward ও {base}-এর উপরে")
    if failed:
        print(
            "\n❌ push-history-guard: ইতিহাস-ধ্বংস আটকানো হলো (কিছুই push হয়নি)।\n"
            "   স্বাভাবিক পথ: `git fetch origin && git rebase origin/main`, তারপর আবার push।\n"
            "   সচেতন ব্যতিক্রম হলে (এবং কেউ ক্ষতিগ্রস্ত হবে না নিশ্চিত হলে):\n"
            "     ALLOW_NON_FF=1 (force-push) / ALLOW_STALE=1 (stale tree) / "
            "SKIP_PUSH_HISTORY_GUARD=1 (পুরো গার্ড)",
            file=sys.stderr,
        )
        return 1
    print("[push-history-guard] ✅ সব রেফ নিরাপদ — force-push নেই, stale tree নেই")
    return 0


def run_self_test() -> int:
    """বাংলা: গিট-হীন hermetic প্রমাণ — রেফ-ভাগ, সিদ্ধান্ত আর বাইপাস তিনটাই।"""
    failures: list[str] = []
    # 1) পার্সিং: ম্যালফর্মড লাইন চুপচাপ বাদ, বৈধ চার-কলাম রাখা
    refs = parse_refs("refs/heads/a sha1 refs/heads/a sha2\nbroken line\n")
    if refs != [("refs/heads/a", "sha1", "refs/heads/a", "sha2")]:
        failures.append(f"parse_refs mis-parsed: {refs}")
    # 2) ট্যাগ ও main এড়িয়ে যায় (double ownership নয়)
    zero = "0" * 40
    if judge_ref(("refs/tags/v1", "a", "refs/tags/v1", zero)):
        failures.append("a tag push must not be judged")
    if judge_ref(("refs/heads/main", "a", "refs/heads/main", "b")):
        failures.append("main is the other hook's job, not this guard's")
    # 3) নতুন ব্রাঞ্চ: ধ্বংস করার কিছু নেই, কিন্তু stale tree তখনও ভুল
    problems = judge_ref(("refs/heads/new", "a", "refs/heads/new", zero), base="origin/main")
    if not any("STALE-TREE" in p for p in problems):
        failures.append("a new branch off a stale base must still be caught")
    if any("NON-FAST-FORWARD" in p for p in problems):
        failures.append("a brand-new branch cannot be a force-push")
    # 4) বাইপাসগুলো সত্যিই বাইপাস করে
    if judge_ref(("refs/heads/x", "a", "refs/heads/x", "b"), allow_non_ff=True, allow_stale=True):
        failures.append("--allow-non-ff/--allow-stale must clear both verdicts")
    # 5) stdin খালি হলে ব্লক নয় (কিছু push হচ্ছে না)
    if check("") != 0:
        failures.append("an empty stdin must not block")
    if failures:
        for failure in failures:
            print(f"❌ {failure}", file=sys.stderr)
        return 1
    print("✅ push-history-guard self-test: parse, skip-list, stale/non-ff verdicts and bypasses all hold")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Force-push ও stale-tree আটকাও (feature branch)")
    parser.add_argument("--self-test", action="store_true", help="hermetic proof of the guard itself")
    parser.add_argument("--base", default="origin/main", help="তুলনার বেস (ডিফল্ট origin/main)")
    parser.add_argument("--allow-non-ff", action="store_true", help="force-push সচেতনভাবে অনুমোদন")
    parser.add_argument("--allow-stale", action="store_true", help="stale tree সচেতনভাবে অনুমোদন")
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    return check(sys.stdin.read(), base=args.base,
                 allow_non_ff=args.allow_non_ff, allow_stale=args.allow_stale)


if __name__ == "__main__":
    raise SystemExit(main())
