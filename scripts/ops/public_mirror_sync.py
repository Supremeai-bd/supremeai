#!/usr/bin/env python3
"""Bi-directional file mirror: supremeai-public (repo root) ↔ supremeai `public-mirror/`.

বাংলা মন্তব্য (Bi-Directional File Mirror Sync):
  * pull — supremeai-public main-এ push হলে (`public-main-push` dispatch) পাবলিকের ট্র্যাকড ফাইলের হুবহু
    কপি `public-mirror/`-এ বসিয়ে `mirror/public-to-private` ব্রাঞ্চে কমিট করে supremeai-তে `auto-sync` PR খোলে/হালনাগাদ করে।
  * push — supremeai main-এ `public-mirror/**` বদলালে উল্টো দিকে `mirror/private-to-public` PR খোলে supremeai-public-এ।
  * check — ড্রিফট রিপোর্ট (exit 1 = অমিল); mirror_registry-র drift_guard।
  লুপ প্রতিরোধ (দুই স্তর): (১) কমিট/PR শিরোনামে `[skip-mirror-sync]` সোর্স-ট্যাগ — ট্রিগার স্তরে বাদ;
  (২) কনটেন্ট-সমতা — দুই পাশ বাইট-সমান হলে কিছুই কমিট হয় না, তাই ইকো সবসময় no-op।
  নিরাপত্তা: মিরর ফোল্ডার খালি/অনুপস্থিত হলে push কখনো চলে না (পুরো পাবলিক রিপো মুছে যাওয়া রোধ);
  গন্তব্যের অর্ধেকের বেশি ফাইল মুছতে হলে --allow-mass-delete ছাড়া থামে; প্রথম সিড শুধু --allow-seed দিয়ে।
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess  # nosec B404 - trusted static git/gh argv list only
import sys
from pathlib import Path

MIRROR_DIR = "public-mirror"
SKIP_TAG = "[skip-mirror-sync]"
PUBLIC_REPO = "Supremeai-bd/supremeai-public"
PRIVATE_REPO = "Supremeai-bd/supremeai"
BRANCH = {"pull": "mirror/public-to-private", "push": "mirror/private-to-public"}
MASS_DELETE_RATIO = 0.5


class MirrorRefused(RuntimeError):
    """নিরাপত্তা-রেল ভাঙলে সিঙ্ক থামে (কিছুই লেখা হয় না)।"""


def run(repo: Path, *args: str, check: bool = True) -> str:
    return subprocess.run(list(args), cwd=repo, check=check, capture_output=True, text=True).stdout  # nosec B603 - internal git/gh commands only


def tracked_files(repo: Path, sub: str = "") -> set[str]:
    """git-ট্র্যাকড ফাইল (sub-এর সাপেক্ষে) — untracked/ignored জাঙ্ক কখনো মিরর হয় না।"""
    out = run(repo, "git", "ls-files", "-z", "--", sub or ".")
    prefix = f"{sub.rstrip('/')}/" if sub else ""
    return {p[len(prefix):] for p in out.split("\0") if p and p.startswith(prefix)}


def _same(src: Path, dst: Path) -> bool:
    if src.is_symlink() or dst.is_symlink():
        return src.is_symlink() and dst.is_symlink() and os.readlink(src) == os.readlink(dst)
    if not dst.is_file():
        return False
    if (src.stat().st_mode & 0o111) != (dst.stat().st_mode & 0o111):
        return False
    return src.read_bytes() == dst.read_bytes()


def _lfs_pointer(path: Path) -> tuple[str, int] | None:
    # বাংলা মন্তব্য: symlink target পড়ব না; header সীমিত, পুরো asset memory-তে নয়।
    if path.is_symlink():
        return None
    with path.open("rb") as stream:
        header = stream.read(1025)
    if not header.startswith(b"version https://git-lfs.github.com/spec/v1"):
        return None
    oids = re.findall(rb"(?m)^oid sha256:([a-f0-9]{64})\r?$", header)
    sizes = re.findall(rb"(?m)^size ([0-9]+)\r?$", header)
    if len(header) > 1024 or len(oids) != 1 or len(sizes) != 1:
        raise MirrorRefused(f"LFS pointer malformed: {path.name}")
    return oids[0].decode("ascii"), int(sizes[0])


def _verified_binary(path: Path, pointer: tuple[str, int]) -> bool:
    if path.is_symlink() or not path.is_file() or path.stat().st_size != pointer[1]:
        return False
    if _lfs_pointer(path) is not None:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == pointer[0]


def plan(src_root: Path, src_files: set[str], dst_root: Path, dst_files: set[str], *,
         preserve_materialized: bool = False) -> tuple[list[str], list[str]]:
    # বাংলা মন্তব্য: সব pointer যাচাই apply/delete-এর আগে; pointer==pointer-ও healthy নয়।
    preserved: set[str] = set()
    for rel in sorted(src_files):
        pointer = _lfs_pointer(src_root / rel)
        if pointer is None:
            continue
        if preserve_materialized and _verified_binary(dst_root / rel, pointer):
            preserved.add(rel)
            continue
        raise MirrorRefused(f"LFS pointer unresolved: {rel}; hydrate the source with git lfs pull before mirroring")
    if preserved:
        print(f"::warning::Preserved {len(preserved)} verified LFS binaries; source still contains pointers and needs repair")
    copies = sorted(rel for rel in src_files - preserved if not _same(src_root / rel, dst_root / rel))
    deletes = sorted(dst_files - src_files)
    return copies, deletes


def apply(src_root: Path, dst_root: Path, copies: list[str], deletes: list[str]) -> None:
    for rel in deletes:
        target = dst_root / rel
        if target.is_symlink() or target.is_file():
            target.unlink()
        parent = target.parent
        while parent != dst_root and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
    for rel in copies:
        src, dst = src_root / rel, dst_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_symlink() or dst.is_file():
            dst.unlink()
        elif dst.is_dir():
            shutil.rmtree(dst)
        if src.is_symlink():
            dst.symlink_to(os.readlink(src))
        else:
            shutil.copy2(src, dst)


def guard(direction: str, src_files: set[str], dst_files: set[str], deletes: list[str], *, allow_mass_delete: bool) -> None:
    if not src_files:
        raise MirrorRefused(f"{direction}: source tree is empty — refusing (would wipe the destination)")
    if dst_files and len(deletes) > MASS_DELETE_RATIO * len(dst_files) and not allow_mass_delete:
        raise MirrorRefused(
            f"{direction}: would delete {len(deletes)}/{len(dst_files)} files — re-run with --allow-mass-delete"
        )


def commit_and_pr(repo: Path, pathspec: str, branch: str, target_repo: str, title: str, body: str, dry: bool) -> str:
    if not run(repo, "git", "status", "--porcelain", "--", pathspec).strip():
        return "in-sync"
    if dry:
        return "would-commit"
    run(repo, "git", "checkout", "-B", branch)
    run(repo, "git", "add", "-A", "-f", "--", pathspec)
    run(repo, "git", "commit", "-q", "-m", title, "-m", body)
    run(repo, "git", "push", "-f", "origin", f"HEAD:refs/heads/{branch}")
    existing = run(repo, "gh", "pr", "list", "--repo", target_repo, "--head", branch, "--state", "open",
                   "--json", "number", "--jq", ".[0].number", check=False).strip()
    if existing:
        return f"updated #{existing}"
    run(repo, "gh", "label", "create", "auto-sync", "--repo", target_repo, "--color", "0e8a16", check=False)
    url = run(repo, "gh", "pr", "create", "--repo", target_repo, "--base", "main", "--head", branch,
              "--title", title, "--body", body, "--label", "auto-sync").strip()
    return f"opened {url}"


def sync(direction: str, repo_dir: Path, public_dir: Path, *, source_sha: str = "", allow_seed: bool = False,
         allow_mass_delete: bool = False, dry: bool = False) -> str:
    mirror_root = repo_dir / MIRROR_DIR
    if direction == "pull":
        if not mirror_root.is_dir() and not allow_seed:
            return f"skipped: {MIRROR_DIR}/ not seeded yet (run once with --allow-seed via workflow_dispatch)"
        src_root, src_files = public_dir, tracked_files(public_dir)
        dst_root, dst_files = mirror_root, tracked_files(repo_dir, MIRROR_DIR)
        git_root, pathspec, target, origin = repo_dir, MIRROR_DIR, PRIVATE_REPO, PUBLIC_REPO
    else:
        src_root, src_files = mirror_root, tracked_files(repo_dir, MIRROR_DIR)
        dst_root, dst_files = public_dir, tracked_files(public_dir)
        git_root, pathspec, target, origin = public_dir, ".", PUBLIC_REPO, PRIVATE_REPO
    copies, deletes = plan(src_root, src_files, dst_root, dst_files, preserve_materialized=direction == "pull")
    guard(direction, src_files, dst_files, deletes, allow_mass_delete=allow_mass_delete)
    if not copies and not deletes:
        return "in-sync"
    if dry:
        return f"would sync: copy={len(copies)} delete={len(deletes)}"
    dst_root.mkdir(parents=True, exist_ok=True)
    apply(src_root, dst_root, copies, deletes)
    sha = source_sha[:12] or "HEAD"
    title = f"chore(mirror): sync from {origin.split('/')[-1]}@{sha} {SKIP_TAG}"
    body = (
        f"Automated bi-directional mirror sync ({origin} → {target}).\n\n"
        f"- copied/updated: {len(copies)}\n- deleted: {len(deletes)}\n\n"
        f"`{SKIP_TAG}` = এই কমিট মিরর-বট এনেছে; উল্টো দিকে আবার সিঙ্ক হবে না (কনটেন্ট-সমতা চেকও আছে)।"
    )
    return commit_and_pr(git_root, pathspec, BRANCH[direction], target, title, body, dry)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("direction", choices=["pull", "push", "check"])
    parser.add_argument("--repo-dir", default=".")
    parser.add_argument("--public-dir", required=True)
    parser.add_argument("--source-sha", default="")
    parser.add_argument("--allow-seed", action="store_true")
    parser.add_argument("--allow-mass-delete", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    repo_dir, public_dir = Path(args.repo_dir).resolve(), Path(args.public_dir).resolve()
    try:
        if args.direction == "check":
            copies, deletes = plan(public_dir, tracked_files(public_dir), repo_dir / MIRROR_DIR,
                                   tracked_files(repo_dir, MIRROR_DIR))
            print(f"drift: copy={len(copies)} delete={len(deletes)}")
            for rel in (copies + deletes)[:50]:
                print(f"  {rel}")
            return 1 if copies or deletes else 0
        result = sync(args.direction, repo_dir, public_dir, source_sha=args.source_sha, allow_seed=args.allow_seed,
                      allow_mass_delete=args.allow_mass_delete, dry=args.dry_run)
    except MirrorRefused as exc:
        print(f"::error::mirror sync refused: {exc}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as exc:
        print(f"::error::mirror sync failed: {exc.cmd[:3]} → {exc.stderr.strip()[:300]}", file=sys.stderr)
        return 1
    if result.startswith("skipped"):
        # বাংলা মন্তব্য (#1371): সিড না-হওয়া মিরর প্রতিটি সিঙ্ক নীরবে বাদ দিত (সবুজ চেক, কোনো কাজ নয়) —
        # এখন ::warning:: annotation, যাতে রান-সারাংশে স্পষ্ট দেখা যায়; exit 0 অক্ষত (সিড owner-সিদ্ধান্ত)।
        print(f"::warning::mirror {args.direction}: {result}")
        return 0
    print(f"mirror {args.direction}: {result}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
