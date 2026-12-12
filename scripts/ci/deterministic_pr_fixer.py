#!/usr/bin/env python3
"""deterministic_pr_fixer — স্তর ২: `hold:ci-failed` PR-এর `.env.example` drift deterministic-ভাবে ঠিক করে।

বাংলা (#2094, #2190-এর সংশোধিত রূপ):
- **সনাক্তকরণ annotation দিয়ে, job-নাম দিয়ে নয়।** `generate_env_example.py --check` চলে
  `run_all_guards`-এর ভেতরে, তাই কোনো job-নামে ".env.example" থাকে না — আগের job-নাম-ভিত্তিক
  ম্যাপিং কখনো মিলত না। এখন `run_all_guards` লাল guard-এর নাম annotation-এ লেখে
  (`::error title=Guard failed::…`), আমরা সেটাই পড়ি।
- **Prettier বাদ:** এই repo-র CI-তে কোনো Prettier gate নেই — সেই ধরনটা কখনো ট্রিগার হত না।
- আগের সংস্করণ generator চালাত workflow-এর নিজের checkout-এ (`cwd` ছাড়া) — PR clone-এ কিছুই
  বদলাত না, সবসময় "no_change"। এখন PR clone-এ, secret-মুক্ত sandbox-এ (`run_untrusted`)।
- **দুই phase, দুই আলাদা job (আলাদা runner VM):** `plan` — secret-মুক্ত job-এ PR-এর generator চালায়
  (generator PR-এর `config_classification.py` import করে, তাই PR কোড চলে); `apply` — push token-ওয়ালা
  job, PR কোড কখনো চালায় না, শুধু `.env.example` লেখা আলাদা পরিষ্কার clone থেকে push করে।
  একই runner-এ হলে PR-এর পটভূমি process `/proc/<pid>/environ` থেকে token পড়তে পারত।
- Cap: প্রতি PR-এ মোট `MAX_FIXES_PER_PR` বার (bot push নতুন SHA দেয় — per-SHA cap লুপ করত)।
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import self_heal_common as common  # বাংলা: script-mode-এ sibling import (scripts/ci নিজেই import-পথের প্রথমে)

MARKER = "bounded-ci-fix"
MAX_FIXES_PER_PR = int(os.environ.get("SELF_HEAL_MAX_DETERMINISTIC_FIXES", "2"))
MAX_ENV_BYTES = 400_000
ENV_EXAMPLE = ".env.example"
#: বাংলা: এই লেখা failed job-নামে বা failure annotation-এ থাকলে `.env.example` drift।
_ENV_SIGNALS = ("generate_env_example", ".env.example")


def fix_kind_for(failed_jobs: list[str], evidence: list[dict[str, str]]) -> str | None:
    """বাংলা: কোন deterministic fix প্রযোজ্য (এখন শুধু `env_example`); নইলে None (স্তর ৩-এর বিষয়)।"""
    texts = [*failed_jobs, *(f"{e.get('path', '')} {e.get('message', '')}" for e in evidence)]
    if any(signal in text for text in texts for signal in _ENV_SIGNALS):
        return "env_example"
    return None


def plan_fixes(prs: list[dict[str, Any]], *, max_fixes: int = MAX_FIXES_PER_PR) -> dict[str, Any]:
    planned: list[dict[str, Any]] = []
    skipped_cap: list[int] = []
    for pr in prs:
        if not common.eligible(pr):
            continue
        kind = fix_kind_for(pr.get("failed_jobs") or [], pr.get("evidence") or [])
        if not kind:
            continue
        if common.marker_total(pr.get("comments") or [], MARKER) >= max_fixes:
            skipped_cap.append(int(pr["number"]))
            continue
        planned.append({"number": int(pr["number"]), "kind": kind, "head_sha": pr["headRefOid"],
                        "branch": pr["headRefName"]})
    return {"planned": planned, "skipped_cap": skipped_cap}


def regenerate_env_example(remote: str, branch: str, head_sha: str) -> str | None:
    """বাংলা: PR clone-এ (secret-মুক্ত sandbox) generator চালিয়ে নতুন `.env.example`; বদল না হলে/ব্যর্থ হলে None।"""
    with tempfile.TemporaryDirectory() as tmp:
        work = str(Path(tmp, "work"))
        if not common.checkout(remote, branch, head_sha, work):  # বাংলা: public repo — token ছাড়াই clone
            return None
        env_file = Path(work, ENV_EXAMPLE)
        before = env_file.read_text(encoding="utf-8") if env_file.is_file() and not env_file.is_symlink() else ""
        gen = common.run_untrusted([sys.executable, "scripts/ci/generate_env_example.py"], work)
        if gen.returncode != 0 or not env_file.is_file() or env_file.is_symlink():
            return None
        after = env_file.read_text(encoding="utf-8")
        return after if after != before and len(after) <= MAX_ENV_BYTES else None


def build_fixes(repo: str, plan: dict[str, Any], *, remote: str = "") -> list[dict[str, Any]]:
    """বাংলা (phase ১, secret-মুক্ত job): প্রতিটি planned PR-এর নতুন `.env.example` কনটেন্ট।"""
    remote = remote or f"https://github.com/{repo}.git"
    fixes = []
    for item in plan["planned"]:
        content = regenerate_env_example(remote, item["branch"], item["head_sha"])
        fixes.append({**item, "content": content})
        print(f"PR #{item['number']}: {'drift found' if content is not None else 'no_change'}")
    return fixes


def apply_fixes(repo: str, fixes: list[dict[str, Any]], *, token: str, dry_run: bool,
                live: dict[int, dict[str, Any]], remote: str = "") -> list[str]:
    """বাংলা (phase ২, PR কোড কখনো চলে না): live head ও cap আবার যাচাই করে শুধু `.env.example` push।"""
    remote = remote or f"https://github.com/{repo}.git"
    errors: list[str] = []
    for item in fixes:
        num, sha = int(item["number"]), str(item["head_sha"])
        pr = live.get(num)
        if not pr or pr.get("headRefOid") != sha or not common.eligible(pr) \
                or common.marker_total(pr.get("comments") or [], MARKER) >= MAX_FIXES_PER_PR:
            print(f"PR #{num}: stale (head moved / cap / ineligible) — skip")
            continue
        content = item.get("content")
        if isinstance(content, str) and len(content) > MAX_ENV_BYTES:
            content = None
        if dry_run:
            print(f"[dry-run] PR #{num}: {'push' if content else 'comment no_change'} on {sha[:12]}")
            continue
        result = "no_change" if not isinstance(content, str) else common.push_files(
            remote, str(item["branch"]), sha, {ENV_EXAMPLE: content},
            "chore(ci): regenerate .env.example (bounded deterministic fixer)", token=token)
        if result in ("pushed", "no_change"):
            note = ("🤖 স্তর-২ deterministic fix: `.env.example` নতুন করে তৈরি করে push হলো — নতুন CI চলছে।"
                    if result == "pushed" else
                    "ℹ️ স্তর-২: `.env.example` generator কোনো বদল দেয়নি — লাল অন্য কারণে (স্তর ৩/মানুষ)।")
            common.comment(repo, num, f"<!-- {MARKER}:{sha[:12]}:1 -->\n{note}", dry_run=False)
        elif result == "error":
            errors.append(f"PR #{num} env_example fix errored")
        print(f"PR #{num}: {result}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bounded deterministic fixer for .env.example drift.")
    parser.add_argument("mode", choices=("plan", "apply"),
                        help="plan = secret-free job (runs PR generator); apply = push job (never runs PR code)")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "Supremeai-bd/supremeai"))
    parser.add_argument("--fixes", default="self-heal-fixes.json", help="plan output / apply input")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        prs = common.list_failed_prs(args.repo)
    except Exception as exc:  # noqa: BLE001 - advisory lane never blocks the queue
        print(f"::warning::deterministic fixer: PR list unavailable ({type(exc).__name__})")
        return 0
    if args.mode == "plan":
        plan = plan_fixes(prs)
        Path(args.fixes).write_text(json.dumps(build_fixes(args.repo, plan), ensure_ascii=False), encoding="utf-8")
        print(f"deterministic_pr_fixer plan: planned={[p['number'] for p in plan['planned']]} "
              f"skipped_cap={plan['skipped_cap']}")
        return 0
    # বাংলা: token শুধু env থেকে — CLI argument হলে process-list-এ দেখা যেত।
    token = os.environ.get("GH_TOKEN", "")
    if not token and not args.dry_run:
        print("::notice::GH_TOKEN নেই — স্তর-২ apply skip।")
        return 0
    try:
        fixes = json.loads(Path(args.fixes).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        fixes = []
    live = {int(pr["number"]): pr for pr in prs}
    for err in apply_fixes(args.repo, fixes if isinstance(fixes, list) else [], token=token,
                           dry_run=args.dry_run, live=live):
        print(f"::warning::{err}")
    return 0  # বাংলা: fixer ব্যর্থতা queue থামায় না।


if __name__ == "__main__":
    raise SystemExit(main())
