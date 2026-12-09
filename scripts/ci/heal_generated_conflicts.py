#!/usr/bin/env python3
"""Heal PR merge conflicts that sit ONLY in generated files (scripts/ops/_INDEX.md, docs/generated/).

বাংলা (২০২৬-১২-০৯ root cause): generated index-এর header-এ timestamp/count থাকে, তাই যে PR-ই
এটা regenerate করে commit করেছে, main এগোলেই সে বাকি সবার সাথে conflict করে। #1999, #2001 ও #2002
একসাথে hold:merge-conflict-এ পড়েছিল। রিপোর নীতি অনুযায়ী (run_all_guards: "PR-এ _INDEX.md ছোঁয়া বন্ধ —
মার্জের পর main/ops-এ অটো-রিজেনারেট হয়") PR-এর কপির কোনো মূল্য নেই। তাই সমাধান: PR branch-এ main
merge করে generated ফাইলে main-এর কপি নেওয়া।

Safety contract:
- Only git runs. No PR code (generator, hooks, filters) ever executes with the token.
- If ANY other file conflicts, the merge is aborted and nothing is pushed (real conflicts stay with the author).
- Same-repo, open, non-draft PRs only. The fetched head must equal the API head, and the push is a plain
  fast-forward, so a concurrent author push wins and we retry on the next tick.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess  # nosec B404 - static list-argv git/gh invocations only
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tiny_brain_pr_guard import is_generated_path  # noqa: E402 — one SSOT for "generated"

GIT = ["git", "-c", "user.name=github-actions[bot]",
       "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com"]


# বাংলা: main সরার ঠিক পরে GitHub mergeability lazily গোনে — `unknown` মানে "এখনো জানি না", clean নয়।
# প্রথম রানে সব PR unknown থাকায় healer কিছুই ধরেনি; তাই unknown-ও candidate (clean merge হলে push হয় না)।
HEALABLE_STATES = frozenset({"dirty", "unknown"})


def candidates(prs: list[dict], repo: str) -> list[dict]:
    """Open, non-draft, same-repo PRs that GitHub reports as conflicting, or has not judged yet."""
    out = []
    for pr in prs:
        head = pr.get("head") or {}
        if (pr.get("state") == "open" and not pr.get("draft")
                and (head.get("repo") or {}).get("full_name") == repo
                and (pr.get("mergeable_state") or "unknown") in HEALABLE_STATES
                and head.get("ref") and head.get("sha")):
            out.append(pr)
    return out


def heal(url: str, ref: str, expected_sha: str, *, run: Callable[..., subprocess.CompletedProcess] | None = None) -> str:
    """Return healed | clean | real-conflict | error. Pushes only when healed."""
    with tempfile.TemporaryDirectory() as tmp:
        def git(*args: str) -> subprocess.CompletedProcess:
            return (run or subprocess.run)([*GIT, "-C", tmp, *args], text=True, capture_output=True,  # nosec B603
                                           timeout=300, check=False)

        if git("init", "-q").returncode or git(
                "fetch", "-q", "--filter=blob:none", url,
                "+refs/heads/main:refs/remotes/main", f"+refs/heads/{ref}:refs/remotes/head").returncode:
            return "error"
        if git("rev-parse", "refs/remotes/head").stdout.strip() != expected_sha:
            return "error"  # বাংলা: API-র পরে head বদলেছে — পরের tick-এ আবার।
        if git("checkout", "-q", "-B", "work", "refs/remotes/head").returncode:
            return "error"
        merge = git("merge", "--no-ff", "--no-edit", "-m",
                    f"Merge main into {ref} (queue: generated-file conflict resolved with main's copy)",
                    "refs/remotes/main")
        if merge.returncode == 0:
            return "clean"  # বাংলা: git-এ conflict নেই (GitHub-এর dirty বাসি) — update-branch-ই যথেষ্ট।
        unmerged = [p for p in git("diff", "--name-only", "--diff-filter=U").stdout.splitlines() if p]
        if not unmerged:
            # বাংলা: merge ব্যর্থ অথচ কোনো conflict-ফাইল নেই = পরিবেশ/git ত্রুটি, আসল conflict নয় (আগে ভুলে real-conflict বলত)।
            _detail(ref, "merge failed without conflicted paths: " + _tail(merge, url))
            git("merge", "--abort")
            return "error"
        real = [p for p in unmerged if not is_generated_path(p)]
        if real:
            _detail(ref, "non-generated conflicts: " + ", ".join(real[:10]))
            git("merge", "--abort")
            return "real-conflict"
        for path in unmerged:
            # বাংলা: main-কে merge করা হচ্ছে, তাই --theirs = main-এর কপি; main-এ মুছে গেলে মুছি।
            if git("checkout", "--theirs", "--", path).returncode == 0:
                step = git("add", "--", path)
            else:
                step = git("rm", "-q", "--", path)
            if step.returncode:
                git("merge", "--abort")
                return "error"
        if git("commit", "-q", "--no-edit").returncode:
            return "error"
        return "healed" if git("push", "-q", url, f"HEAD:refs/heads/{ref}").returncode == 0 else "error"


def _tail(proc: subprocess.CompletedProcess, url: str) -> str:
    """Last lines of git output for diagnosis — never the token-bearing URL."""
    text = " | ".join(((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()[-4:])
    return re.sub(r"x-access-token:[^@\s]+@", "x-access-token:***@", text.replace(url, "<repo-url>"))[:400]


def _detail(ref: str, message: str) -> None:
    print(f"::notice::heal-generated-conflicts detail ({ref}): {message}")


def _gh_json(path: str) -> list | dict:
    out = subprocess.run(["gh", "api", path], text=True, capture_output=True, timeout=60, check=True)  # nosec B603 B607
    return json.loads(out.stdout)


def _settled(repo: str, number: int, *, tries: int = 4, wait: float = 3.0) -> dict:
    """PR detail, polled briefly so GitHub can finish computing mergeability after a main push."""
    pr: dict = {}
    for attempt in range(tries):
        pr = _gh_json(f"repos/{repo}/pulls/{number}")  # type: ignore[assignment]
        if not isinstance(pr, dict) or pr.get("mergeable_state") not in (None, "unknown"):
            break
        if attempt + 1 < tries:
            time.sleep(wait)
    return pr


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    token = os.environ.get("GH_TOKEN", "")
    if not token and not args.dry_run:
        print("::warning::heal-generated-conflicts: no GH_TOKEN; skipped")
        return 0
    try:
        listing = _gh_json(f"repos/{args.repo}/pulls?state=open&per_page=100")
        # বাংলা: list endpoint mergeable_state দেয় না — PR-প্রতি detail লাগে।
        prs = [_settled(args.repo, p["number"]) for p in listing if isinstance(p, dict)]
    except (subprocess.SubprocessError, ValueError, KeyError) as exc:
        print(f"::warning::heal-generated-conflicts: PR listing unavailable ({type(exc).__name__}); skipped")
        return 0
    url = f"https://x-access-token:{token}@github.com/{args.repo}.git"
    for pr in candidates([p for p in prs if isinstance(p, dict)], args.repo):
        number, ref, sha = pr["number"], pr["head"]["ref"], pr["head"]["sha"]
        if args.dry_run:
            print(f"[dry] would try #{number} ({ref} @ {sha[:7]})")
            continue
        result = heal(url, ref, sha)
        print(f"::notice::heal-generated-conflicts: #{number} → {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
