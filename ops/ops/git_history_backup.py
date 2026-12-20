#!/usr/bin/env python3
"""Weekly full-history `git bundle` → TelDrive backup, plus an admin-only, backup-gated history squash.

বাংলা মন্তব্য (TelDrive Backup + GitHub Size Minimization Plan §২):
  * `backup` (CI, সাপ্তাহিক): পূর্ণ হিস্ট্রি (unshallow + সব ব্রাঞ্চ/ট্যাগ) দিয়ে `git bundle create --all`,
    `git bundle verify`, তারপর TelDrive-এ আপলোড (৪৫ MB পার্ট)। `--weekday 7` দিলে শুধু রবিবারে চলে,
    যাতে দৈনিক nightly cron-এ আলাদা pipeline ছাড়াই সাপ্তাহিক ব্যাকআপ হয়।
  * `squash` (শুধু ম্যানুয়াল, admin): আগে নতুন ব্যাকআপ আপলোড নিশ্চিত করে (fail-closed), তারপর
    main-এর বর্তমান tree দিয়ে parent-বিহীন একটি baseline কমিট বানায়। `--push --confirm-history-rewrite`
    ছাড়া কখনো push করে না; push হয় `--force-with-lease` দিয়ে (মাঝে কেউ push করলে ব্যর্থ)।
    ⚠️ main force-push সব খোলা PR/ব্রাঞ্চ অকার্যকর করে — শুধু কিউ খালি থাকলে চালাও।
"""

from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import teldrive_upload


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()# nosec B603 B607 - static list-argv tool call, shell=False  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation


def ensure_full_history(repo: Path) -> None:
    if git(repo, "rev-parse", "--is-bare-repository") == "true":
        return
    if git(repo, "rev-parse", "--is-shallow-repository") == "true":
        git(repo, "fetch", "--unshallow", "--tags", "origin")
    git(repo, "fetch", "--tags", "origin", "+refs/heads/*:refs/remotes/origin/*")


def create_bundle(repo: Path, out_dir: Path, label: str) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    head = git(repo, "rev-parse", "--short=12", "HEAD")
    bundle = out_dir / f"{label}-{stamp}-{head}.bundle"
    git(repo, "bundle", "create", str(bundle), "--all")
    git(repo, "bundle", "verify", str(bundle))
    return bundle


def backup(repo: Path, label: str, out_dir: Path | None = None, uploader=teldrive_upload.upload_file) -> dict:
    ensure_full_history(repo)
    with tempfile.TemporaryDirectory() as tmp:
        bundle = create_bundle(repo, out_dir or Path(tmp), label)
        commits = git(repo, "rev-list", "--all", "--count")
        receipts = uploader(bundle, f"git bundle {label} commits={commits} head={git(repo, 'rev-parse', 'HEAD')}")
        return {"label": label, "bundle": bundle.name, "bytes": bundle.stat().st_size, "commits": int(commits), "receipts": receipts}


def squash(repo: Path, label: str, branch: str, remote: str, push: bool, confirmed: bool) -> int:
    receipt = backup(repo, label)
    if not receipt["receipts"]:
        print("::error::backup not confirmed — refusing to squash", file=sys.stderr)
        return 1
    git(repo, "fetch", remote, branch)
    old = git(repo, "rev-parse", f"{remote}/{branch}")
    message = (
        "chore: squash git history into clean baseline\n\n"
        f"Previous head: {old}\nTelDrive bundle: {receipt['bundle']} sha256={receipt['receipts'][0]['sha256']}\n"
        f"Telegram message ids: {[r['message_id'] for r in receipt['receipts']]}\n[skip-mirror-sync]"
    )
    new = git(repo, "commit-tree", f"{old}^{{tree}}", "-m", message)
    command = ["git", "-C", str(repo), "push", f"--force-with-lease={branch}:{old}", remote, f"{new}:refs/heads/{branch}"]
    print(json.dumps({"backup": receipt, "old_head": old, "new_baseline": new, "push_command": " ".join(command)}, indent=2))
    if not push:
        print("Dry plan only. Re-run with --push --confirm-history-rewrite (admin bypass required).")
        return 0
    if not confirmed:
        print("::error::--push requires --confirm-history-rewrite", file=sys.stderr)
        return 2
    return subprocess.call(command)  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("backup", "squash"):
        p = sub.add_parser(name)
        p.add_argument("--repo-dir", default=".")
        p.add_argument("--label", default="")
    b = sub.choices["backup"]
    b.add_argument("--weekday", type=int, default=0, help="1=Mon … 7=Sun; 0 = always")
    b.add_argument("--receipt", default="", help="write receipt JSON here")
    s = sub.choices["squash"]
    s.add_argument("--branch", default="main")
    s.add_argument("--remote", default="origin")
    s.add_argument("--push", action="store_true")
    s.add_argument("--confirm-history-rewrite", action="store_true")
    args = parser.parse_args(argv)
    repo = Path(args.repo_dir).resolve()
    label = args.label or repo.name.removesuffix(".git")
    try:
        if args.cmd == "squash":
            return squash(repo, label, args.branch, args.remote, args.push, args.confirm_history_rewrite)
        if args.weekday and datetime.now(timezone.utc).isoweekday() != args.weekday:
            print(f"git-bundle backup runs only on ISO weekday {args.weekday}; skipping today.")
            return 0
        receipt = backup(repo, label)
    except (teldrive_upload.TelDriveError, subprocess.CalledProcessError) as exc:
        print(f"::error::git history backup failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(receipt, indent=2))
    if args.receipt:
        Path(args.receipt).write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
