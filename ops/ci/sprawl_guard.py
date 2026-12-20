#!/usr/bin/env python3
"""Script Sprawl Guard (Loop 1 of Continuous Governance).

বাংলা মন্তব্য:
এই স্ক্রিপ্টটি নিশ্চিত করে যে ভবিষ্যতে কেউ যেন `scripts/` ডিরেক্টরির রুটে বিচ্ছিন্ন
বা এলোমেলো কোনো নতুন স্ক্রিপ্ট ফাইল (.py, .sh, .js ইত্যাদি) যুক্ত করতে না পারে।
সকল নতুন স্ক্রিপ্ট বা ইউটিলিটি অবশ্যই অনুমোদিত সাব-ডিরেক্টরি (যেমন: `scripts/supremeai_toolkit/`,
`scripts/ci/`, `scripts/agents/`) ইত্যাদিতে সুশৃঙ্খলভাবে সাজিয়ে রাখতে হবে।
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from pathlib import Path
from typing import List, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # scripts/
from lib.auto_adaptive import grandfathered_by_history, reference_count

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# বাংলা মন্তব্য (root-cause fix): পুরনো হার্ডকোড BASELINE_ROOT_SCRIPTS তালিকা
# নিঃশব্দে পচে গিয়েছিল — ৩০টি এন্ট্রির প্রায় সবগুলোই এমন ফাইলের নাম যারা আজ
# scripts/ রুটে নেই (সাব-ডিরেক্টরিতে সরানো হয়েছে), তবু তালিকায় টিকে ছিল।
# হাতে-লেখা allowlist-এর বদলে এখন ২টি জীবন্ত উৎস থেকে baseline derive হয়:
#   ১) base-tree অস্তিত্ব (git ls-tree <base>) — PR-মোডে 'নতুন' মানে সত্যিই base-এ নেই;
#   ২) git-history grandfathering + reference-count (lib.auto_adaptive)
#      — guard-এর জন্মের আগের ফাইল, বা যেখানে-সবাই referenced, দুটোই বৈধ।
# ফলে তালিকা আর কখনো হাতে আপডেট করতে হবে না — rename হলে ধরা পড়ে না,
# আর মৃত নতুন অনাথ স্ক্রিপ্ট (০ reference) ধরা পড়ে।
GUARD_ANCHOR = "scripts/ci/sprawl_guard.py"  # বাংলা: নিজের জন্মতারিখই grandfather-মেয়াদ

# বাংলা মন্তব্য: shallow clone-এ base-tree/history অজানা হলে শুধু এই বর্তমান
# গৃহীত সেট-ই fail-open হয় (লাউড ::warning:: সহ) — অন্য সব নতুন নাম fail-closed।
FALLBACK_LEGACY_ROOT_SCRIPTS: Set[str] = {
    "scripts/__init__.py",
    "scripts/pre_push_hook.py",
    "scripts/pre_push_shared.sh",
    "scripts/setup_git_hooks.py",
    "scripts/validate_schemas.py",
}

APPROVED_DOMAINS: Set[str] = {
    "agents",
    "ai",
    "benchmarks",
    "ci",
    "db",
    "dev",
    "docker",
    "git",
    "lib",
    "maintenance",
    "monitoring",
    "quality",
    "release",
    "security",
    "supremeai_toolkit",
    "tests",
}


def is_root_sprawl_path(filepath: str) -> bool:
    """
    বাংলা মন্তব্য: ফাইলটি কি scripts/ এর সরাসরি রুটে অবস্থিত?
    e.g. 'scripts/new_script.py' -> True
         'scripts/ci/sprawl_guard.py' -> False
    """
    clean = filepath.replace("\\", "/").strip().removeprefix("./")
    parts = clean.split("/")
    return len(parts) == 2 and parts[0] == "scripts"


def get_base_tree_files(base_ref: str) -> Set[str]:
    """বাংলা মন্তব্য: base ref-এর গাছে যা আছে — PR-মোডে 'নতুন'-এর সংজ্ঞা এটাই।"""
    # বাংলা: absolute git path — bandit B607 (partial path) baseline বাড়ে না।
    res = subprocess.run(  # nosec B603 - static list-argv tool invocation, shell=False
        [shutil.which("git") or "git", "ls-tree", "-r", "--name-only", base_ref, "--", "scripts/"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if res.returncode == 0 and res.stdout.strip():
        return {line.strip() for line in res.stdout.splitlines() if line.strip()}
    return set()


def check_changed_files(files: List[dict], base_ref: str = "origin/main") -> Tuple[bool, List[str]]:
    """
    বাংলা মন্তব্য: নতুন যোগ হওয়া (added) ফাইলগুলোর মধ্যে কোনো স্ক্রিপ্ট স্প্রল আছে কি না পরীক্ষা করা।
    'files' হল [{'filename': '...', 'status': 'added'|'modified'|...}]
    baseline = base-tree অস্তিত্ব; base-tree অজানা হলে FALLBACK_LEGACY + লাউড warning।
    """
    offenders: List[str] = []
    base_tree = get_base_tree_files(base_ref)
    legacy = base_tree or FALLBACK_LEGACY_ROOT_SCRIPTS
    legacy_names = {Path(x).name for x in legacy}
    if not base_tree:
        print("::warning::[sprawl] base-tree অজানা (shallow clone) — FALLBACK_LEGACY allowlist ব্যবহার হচ্ছে")

    for item in files:
        filename = item.get("filename", "")
        status = item.get("status", "")

        # শুধু নতুন ফাইল অথবা আনট্র্যাকড ফাইল ভ্যালিডেট করা হয়
        if status in ("added", "untracked", "copied", "A", "??"):
            if is_root_sprawl_path(filename):
                base_name = Path(filename).name
                # বাংলা: base-এ আগেই ছিল (modify/rename) → স্প্রল নয়; জীবন্ত উৎস, হার্ডকোড নয়।
                if filename not in legacy and base_name not in legacy_names:
                    offenders.append(filename)

    if offenders:
        return False, offenders
    return True, []


def get_pr_files(pr_number: int) -> List[dict]:
    """বাংলা মন্তব্য: gh CLI দিয়ে পিআরে পরিবর্তিত ফাইল ও তাদের স্ট্যাটাস ফেচ করা।"""
    try:
        res = subprocess.run(  # nosec B603 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["gh", "pr", "view", str(pr_number), "--json", "files"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if res.returncode != 0:
            print(f"::warning::gh pr view #{pr_number} ব্যর্থ: {res.stderr.strip()}")
            return []
        data = json.loads(res.stdout or "{}")
        # GitHub CLI 'files' ফরম্যাট: [{'path': '...', 'additions': ...}]
        out = []
        for f in data.get("files", []):
            path = f.get("path", "")
            # স্ট্যাটাস নির্ধারণ (gh pr view তে path থাকে)
            out.append({"filename": path, "status": "added"})
        return out
    except Exception as e:
        print(f"::warning::Error fetching PR files: {e}")
        return []


def get_git_tracked_files() -> Set[str]:
    """বাংলা মন্তব্য: গিট ট্র্যাকিংয়ে থাকা সমস্ত scripts/ ফাইলের তালিকা ফেচ করা।"""
    res = subprocess.run(  # nosec B603 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
        ["git", "ls-files", "scripts/"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if res.returncode == 0 and res.stdout.strip():
        return set(res.stdout.splitlines())
    return set()


def get_git_diff_files(base_ref: str = "origin/main") -> List[dict]:
    """বাংলা মন্তব্য: লোকাল git diff থেকে পরিবর্তিত ও যোগ হওয়া ফাইলের তালিকা পাওয়া।"""
    out: List[dict] = []
    try:
        # ১. কমিট হওয়া diff (base_ref এর সাপেক্ষে)
        res = subprocess.run(  # nosec B603 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["git", "diff", "--name-status", f"{base_ref}...HEAD"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            for line in res.stdout.strip().splitlines():
                parts = line.split(maxsplit=1)
                if len(parts) == 2:
                    status_code, path = parts[0], parts[1]
                    status = "added" if status_code.startswith("A") else "modified"
                    out.append({"filename": path, "status": status})

        # ২. আনকমিটেড বা আনট্র্যাকড ফাইল
        st_res = subprocess.run(  # nosec B603 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["git", "status", "--porcelain"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if st_res.returncode == 0 and st_res.stdout.strip():
            for line in st_res.stdout.strip().splitlines():
                if len(line) >= 4:
                    status_code = line[:2].strip()
                    path = line[3:].strip()
                    if status_code in ("A", "??"):
                        out.append({"filename": path, "status": "added"})
    except Exception as e:
        print(f"::warning::Error checking git diff: {e}")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Script Sprawl Guard (Loop 1 of Continuous Maintenance)")
    parser.add_argument("--pr", type=int, default=0, help="PR number to inspect")
    parser.add_argument("--base", default="origin/main", help="Base ref for git diff comparison")
    parser.add_argument("--check-all", action="store_true", help="Scan existing repository for unapproved root scripts")
    args = parser.parse_args()

    print("🛡️ [Loop 1: Script Sprawl Guard] Checking for unauthorized scripts root additions...")

    if args.check_all:
        tracked_files = sorted(get_git_tracked_files())
        root_files = []
        for path_str in tracked_files:
            clean = path_str.replace("\\", "/").strip()
            parts = clean.split("/")
            if len(parts) == 2 and parts[0] == "scripts":
                root_files.append(clean)

        # বাংলা: জীবন্ত baseline — guard-এর জন্মের আগে থাকা ফাইল grandfathered।
        grandfathered, warns = grandfathered_by_history(root_files, GUARD_ANCHOR, REPO_ROOT)
        for w in warns:
            print(f"::warning::{w}")

        offenders = []
        for rel in root_files:
            if rel in grandfathered:
                continue
            # বাংলা: নতুন কিন্তু wired (যেকোনো জায়গায় referenced) → বৈধ; অনাথ + নতুন → স্প্রল।
            refs = reference_count(rel, REPO_ROOT)
            if refs <= 0:
                offenders.append(rel)
            else:
                print(f"  [adaptive] {rel}: git-তারিখ নতুন কিন্তু {refs}টি reference পাওয়া গেছে — অনুমোদিত")

        if offenders:
            print(f"::error::[SCRIPT SPRAWL] {len(offenders)} unapproved root script(s) found in repository:")
            for o in offenders:
                print(f"  ❌ {o}")
            return 1
        print("✅ [Loop 1: Script Sprawl Guard] All git-tracked root scripts pass the adaptive baseline (history + references).")
        return 0

    if args.pr > 0:
        files = get_pr_files(args.pr)
    else:
        files = get_git_diff_files(base_ref=args.base)

    if not files:
        print("✅ No changed files to inspect for script sprawl.")
        return 0

    ok, offenders = check_changed_files(files, base_ref=args.base)
    if not ok:
        print(f"::error::[SCRIPT SPRAWL BLOCKED] {len(offenders)} unapproved script(s) added to 'scripts/' root:")
        for off in offenders:
            print(f"  ❌ {off}")
        print("\n💡 সমাধান (Remediation Rule):")
        print("  ১. 'scripts/' রুটে সরাসরি কোনো নতুন .py, .sh বা স্ক্রিপ্ট ফাইল রাখা নিষিদ্ধ।")
        print("  ২. ফাইলটি ডোমেন সাব-ডিরেক্টরি (যেমন: 'scripts/supremeai_toolkit/' বা 'scripts/ci/')-তে স্থানান্তর করুন।")
        print("  ৩. পুনঃপরীক্ষা করুন: 'python scripts/ci/sprawl_guard.py'")
        return 1

    print("✅ [Loop 1: Script Sprawl Guard] PASS: No unauthorized root script additions detected.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
