#!/usr/bin/env python3
"""Block feature-branch non-fast-forward pushes that would remove remote commits.

Freshness relative to a configured PR base is handled by the separate
warning-only ``pr_branch_freshness.py`` checker. This guard deliberately keeps
only the merge-safety invariant it can prove locally: a remote tip must remain
an ancestor of the pushed SHA unless an explicit, visible override is used.
Git's pre-push protocol is consumed once by the hook and passed to this script.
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
    allow_non_ff: bool = False,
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
    # Freshness is advisory in the dedicated warning-only pre-push checker.
    # Keep this guard's blocking responsibility narrowly on remote-history loss.
    return problems


def check(stdin_text: str, *, allow_non_ff: bool = False) -> int:
    """বাংলা: সব রেফ যাচাই → 0 নিরাপদ, 1 সমস্যা আছে (fail-closed)।"""
    refs = parse_refs(stdin_text)
    if not refs:
        print("[push-history-guard] কোনো ref পাইনি (stdin খালি) — যাচাই করার কিছু নেই", file=sys.stderr)
        return 0
    failed = 0
    for ref in refs:
        branch = ref[2].removeprefix("refs/heads/")
        problems = judge_ref(ref, allow_non_ff=allow_non_ff)
        if problems:
            failed += 1
            for problem in problems:
                print(f"❌ [{branch}] {problem}", file=sys.stderr)
        else:
            print(f"  ✅ {branch}: remote history overwrite নেই (freshness advisory আলাদা)")
    if failed:
        print(
            "\n❌ push-history-guard: remote history overwrite আটকানো হলো (কিছুই push হয়নি)।\n"
            "   অন্যের remote commit বাদ পড়েছে কি না যাচাই করুন; প্রয়োজন হলে নিরাপদে integrate করুন।\n"
            "   সচেতন ব্যতিক্রম: ALLOW_NON_FF=1 অথবা SKIP_PUSH_HISTORY_GUARD=1।",
            file=sys.stderr,
        )
        return 1
    print("[push-history-guard] ✅ সব রেফে remote history overwrite নেই")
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
    # 3) Freshness is not a blocking history verdict, even on a new branch.
    problems = judge_ref(("refs/heads/new", "a", "refs/heads/new", zero))
    if problems:
        failures.append("freshness must not block a push")
    # 4) Non-fast-forward bypass remains explicit.
    if judge_ref(("refs/heads/x", "a", "refs/heads/x", "b"), allow_non_ff=True):
        failures.append("--allow-non-ff must clear the remote-history verdict")
    # 5) stdin খালি হলে ব্লক নয় (কিছু push হচ্ছে না)
    if check("") != 0:
        failures.append("an empty stdin must not block")
    if failures:
        for failure in failures:
            print(f"❌ {failure}", file=sys.stderr)
        return 1
    print("✅ push-history-guard self-test: parse, skip-list, non-ff verdict and bypass hold")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Block remote-history overwrite on feature branches")
    parser.add_argument("--self-test", action="store_true", help="hermetic proof of the guard itself")
    parser.add_argument("--allow-non-ff", action="store_true", help="force-push সচেতনভাবে অনুমোদন")
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    return check(sys.stdin.read(), allow_non_ff=args.allow_non_ff)


if __name__ == "__main__":
    raise SystemExit(main())
