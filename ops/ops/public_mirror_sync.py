#!/usr/bin/env python3
"""Bi-directional file mirror: supremeai-public (repo root) ↔ supremeai `public-mirror/`.

বাংলা মন্তব্য (Bi-Directional File Mirror Sync):
  * pull — supremeai-public main-এ push হলে (`public-main-push` dispatch) পাবলিকের ট্র্যাকড ফাইলের হুবহু
    কপি `public-mirror/`-এ বসিয়ে `mirror/public-to-private` ব্রাঞ্চে কমিট করে supremeai-তে `auto-sync` PR খোলে/হালনাগাদ করে।
  * push — supremeai main-এ `public-mirror/**` বদলালে উল্টো দিকে `mirror/private-to-public` PR খোলে supremeai-public-এ।
  * check — ড্রিফট রিপোর্ট (exit 1 = অমিল); mirror_registry-র drift_guard।
  লুপ প্রতিরোধ (দুই স্তর): (১) কমিট/PR শিরোনামে `[skip-mirror-sync]` সোর্স-ট্যাগ — ট্রিগার স্তরে বাদ;
  (২) কনটেন্ট-সমতা — দুই পাশ বাইট-সমান হলে কিছুই কমিট হয় না, তাই ইকো সবসময় no-op।
  রেস-রোধ (3-way): দুই পাশ শেষ যেখানে সমান ছিল (sync base — পাবলিক ইতিহাসে খোঁজা) তার সাপেক্ষে শুধু
    *উৎস-পাশে বদলানো* ফাইল যায়। গন্তব্য base-এর পর নিজে বদলালে (উৎস বাসি) বা দুই পাশই বদলালে ফাইলটি
    ধরে রাখা হয় — আগে বাসি public-mirror/ push পাবলিক #840-কে নীরবে উল্টে দিয়েছিল (#861), তারপর pull
    সেই উল্টানো মনোরেপোতে আনল (#2041)।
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
from datetime import datetime, timezone
from pathlib import Path

# Script mode (`python3 ops/ops/public_mirror_sync.py`) puts ONLY ops/ops on
# sys.path — `from ops.ci.repo_sync_router import …` then fails silently and
# evict refuses with "repo_sync_router unavailable" (pull-lane red since the
# evict step landed; pre-existing, exposed by the post-#2622 pull run).
# Repo root must be on sys.path BEFORE the router import below.
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from ops.ci.repo_sync_router import plan_diff_sync  # noqa: F401
except ImportError:  # pragma: no cover - direct script execution
    try:
        from scripts.ci.repo_sync_router import plan_diff_sync  # noqa: F401
    except ImportError:
        plan_diff_sync = None  # type: ignore[assignment]

MIRROR_DIR = "public-mirror"
SKIP_TAG = "[skip-mirror-sync]"

# ── MIRROR_SCOPE (Phase 2, #2371) ────────────────────────────────────────────
# বাংলা: effective-scope এখন manifest `two_way` থেকে derive হয় (engine SSOT)।
# আগের hardcoded tuple (Batch 3b, W9) বাতিল: manifest-এ যা declared আর engine
# যা সত্যিই কপি করে — দুটো এক জায়গায়, তাই scope drift কাঠামোগতভাবে অসম্ভব।
# `.github/**` copy বন্ধ (manifest `public_only`), `src/**, src-tauri/**, e2e/**,
# public/**` = `unsynced` (engine never copies), root scope = exact file names
# (সাফিক্স ম্যাচ নয় — AGENTS.md/CHANGELOG.md আর চুপচাপ কপি হবে না)।
# Fail-closed: manifest না পড়া গেলে import-ই বন্ধ (sync চলবে না)।


def derive_scope(manifest_path: Path | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """manifest `two_way` → (dir patterns, exact root file names). Fail-closed.

    Uses `repo_sync_router.load_sync_manifest` (PyYAML when present, stdlib
    fallback otherwise) — one manifest parser, no new dependency for the lane.
    """
    from ops.ci.repo_sync_router import load_sync_manifest

    path = Path(manifest_path) if manifest_path else None
    try:
        data = load_sync_manifest(path) if path else load_sync_manifest()
    except Exception as exc:  # noqa: BLE001 - any parse/IO failure must stop sync
        raise RuntimeError(f"mirror scope derivation failed ({path or 'repo manifest'}): {exc}") from exc
    tw = (data or {}).get("two_way") or {}
    dirs = tuple(f"{d}/**" for d in tw.get("dirs") or [])
    files = tuple(str(f) for f in tw.get("files") or [])
    if not dirs and not files:
        raise RuntimeError(f"manifest two_way is empty — refusing to derive scope: {path}")
    return dirs, files


MIRROR_SCOPE: tuple[str, ...]
MIRROR_ROOT_FILES: tuple[str, ...]
MIRROR_SCOPE, MIRROR_ROOT_FILES = derive_scope()

_TECHNICAL_IGNORES = (
    "**/node_modules/**", "**/__pycache__/**", "**/dist/**", "**/build/**",
    "**/.next/**", "**/coverage/**",
)


def _matches(rel: str, pattern: str) -> bool:
    """glob-ভাষা যেটা এই ফাইলে ব্যবহার হয়: `**`, `dir/**`, `**/dir/**`, বা exact path.

    বাংলা: `fnmatch` এখানে ব্যবহার করা হয়নি — তার `*` slash-ও অতিক্রম করে, ফলে
    `**/node_modules/**` top-level `node_modules/a.js`-এর সাথে মেলে না, আর
    `dir/*` গভীরে চলে যায়। মিরর scope-এ ওই দুই আচরণই ভুল। তাই ছোট, স্পষ্ট
    সেমান্টিক্স: প্যাটার্ন থেকে `**/` আর `/**` বাদ দিয়ে directory-fragment
    বানানো হয়, তারপর পূর্ণ segment হিসেবে মেলানো হয়।
    """
    pat = pattern.strip("/")
    if pat in ("", "**"):
        return True
    if pat.startswith("**/"):
        pat = pat[3:]
    if pat.endswith("/**"):
        pat = pat[:-3]
    rel = rel.strip("/")
    return rel == pat or rel.startswith(pat + "/") or f"/{pat}/" in f"/{rel}/"


def in_scope(rel: str, patterns: tuple[str, ...] | None = None) -> bool:
    """rel (mirror-এর সাপেক্ষে path) কি MIRROR_SCOPE-এর ভেতরে? "**" = সব।"""
    if any(_matches(rel, pat) for pat in _TECHNICAL_IGNORES):
        return False
    rel = rel.lstrip("/")
    if "/" not in rel and rel in MIRROR_ROOT_FILES:
        return True
    return any(_matches(rel, pat) for pat in (patterns or MIRROR_SCOPE))


def scope_counts(files: set[str]) -> dict[str, int]:
    """পরিমাপযোগ্য প্রমাণ: scope-ভেতরে কত, বাইরে কত।"""
    inside = sum(1 for rel in files if in_scope(rel))
    return {"in_scope": inside, "out_of_scope": len(files) - inside}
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


# বাংলা (#2536): PR title এখন পুরো `<owner>/<repo>@<sha>` (trusted_sync_identity-এর
# দাবি) — কিন্তু sync-point শনাক্তকরণ পুরনো bare-repo ফর্মও পড়তে হয় (পুরনো কমিট)।
# দুই ফর্মই মিলবে, নইলে require_base কোনো base না পেয়ে সব sync রিফিউজ করবে।
_PUBLIC_SYNC_RE = re.compile(r"sync from (?:[\w.-]+/)?supremeai-public@([0-9a-f]{7,40})\b")
_PRIVATE_SYNC_RE = re.compile(r"sync from (?:[\w.-]+/)?supremeai@")
_HELD_RE = re.compile(r"(?m)^held-path: (.+?)\s*$")
_LFS_HEADER = b"version https://git-lfs.github.com/spec/v1"
SyncPoint = tuple[str, frozenset[str]]


def _private_sync_messages(repo_dir: Path) -> list[str]:
    """মনোরেপোর pull-sync কমিট মেসেজ (নতুন→পুরোনো); CI checkout shallow হলে API থেকে।"""
    out = run(repo_dir, "git", "log", "-n", "300", "--format=%B%x1e", "--", MIRROR_DIR, check=False)
    messages = [m.strip() for m in out.split("\x1e") if m.strip()]
    if any(_PUBLIC_SYNC_RE.search(m) for m in messages):
        return messages
    if run(repo_dir, "git", "rev-parse", "--is-shallow-repository", check=False).strip() == "true":
        try:
            api = run(repo_dir, "gh", "api", f"repos/{PRIVATE_REPO}/commits?path={MIRROR_DIR}&per_page=50",
                      "--jq", '[.[].commit.message] | join("\\u001e")', check=False)
        except OSError:  # gh নেই — পাবলিক ইতিহাসের সিঙ্ক-পয়েন্টই যথেষ্ট (fail-safe: কম base = বেশি hold)
            api = ""
        messages += [m.strip() for m in api.split("\x1e") if m.strip()]
    return messages


def sync_points(repo_dir: Path, public_dir: Path) -> list[SyncPoint]:
    """দুই পাশ যে পাবলিক কমিটগুলোতে সমান ছিল (নতুন→পুরোনো), প্রতিটির held-path বাদে।

    বাংলা: পাবলিকে মার্জ হওয়া push-sync কমিট, বা মনোরেপো যে পাবলিক SHA pull করেছে। held ফাইল সেই
    মুহূর্তে সমান ছিল না — তাই ওই ফাইলের base আরও পুরোনো সিঙ্ক-পয়েন্ট থেকে আসে।
    """
    pulled: dict[str, frozenset[str]] = {}
    for message in _private_sync_messages(repo_dir):
        match = _PUBLIC_SYNC_RE.search(message.splitlines()[0])
        full = match and run(public_dir, "git", "rev-parse", "--verify", "-q", f"{match.group(1)}^{{commit}}",
                             check=False).strip()
        if full and full not in pulled:
            pulled[full] = frozenset(_HELD_RE.findall(message))
    points: list[SyncPoint] = []
    out = run(public_dir, "git", "log", "-n", "500", "--format=%H%x1f%B%x1e", check=False)
    for record in out.split("\x1e"):
        sha, _, message = record.strip().partition("\x1f")
        if sha in pulled:
            points.append((sha, pulled[sha]))
        elif message and _PRIVATE_SYNC_RE.search(message.splitlines()[0]):
            points.append((sha, frozenset(_HELD_RE.findall(message))))
    return points


def _side_bytes(path: Path) -> bytes | None:
    if path.is_symlink():
        return os.readlink(path).encode()
    return path.read_bytes() if path.is_file() else None


def _equals_base(side: bytes | None, base: bytes | None) -> bool:
    """base-এ LFS pointer থাকলে hydrated binary-কে oid/size দিয়ে মেলানো হয়।"""
    if side == base:
        return True
    if side is None or base is None or not base.startswith(_LFS_HEADER) or side.startswith(_LFS_HEADER):
        return False
    oid = re.search(rb"(?m)^oid sha256:([a-f0-9]{64})\r?$", base)
    size = re.search(rb"(?m)^size ([0-9]+)\r?$", base)
    return bool(oid and size and len(side) == int(size.group(1))
                and hashlib.sha256(side).hexdigest() == oid.group(1).decode("ascii"))


def three_way(src_root: Path, dst_root: Path, copies: list[str], deletes: list[str], public_dir: Path,
              points: list[SyncPoint]) -> tuple[list[str], list[str], dict[str, str]]:
    """উৎস-পাশের বদলই শুধু যায়; গন্তব্য base-এর পর বদলালে ফাইলটি held (dest-newer / conflict / no-base)।"""
    held: dict[str, str] = {}
    for rel in copies + deletes:
        base = next((sha for sha, held_paths in points if rel not in held_paths), None)
        if base is None:
            held[rel] = "no-base"
            continue
        shown = subprocess.run(["git", "show", f"{base}:{rel}"], cwd=public_dir, capture_output=True, check=False)  # nosec B603 B607 - static git argv on the trusted mirror clone
        base_bytes = shown.stdout if shown.returncode == 0 else None
        if _equals_base(_side_bytes(dst_root / rel), base_bytes):
            continue  # গন্তব্য অপরিবর্তিত — উৎসের বদল নিরাপদে যায়
        held[rel] = "dest-newer" if _equals_base(_side_bytes(src_root / rel), base_bytes) else "conflict"
    return [r for r in copies if r not in held], [r for r in deletes if r not in held], held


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


def batch_deferral(open_pr: str, last_merged_at: str, hours: float, now: datetime | None = None) -> str:
    """বাংলা (governance fix C, ২০২৬-১২-১২): pull-mirror PR batching — ৭ দিনে ৩৪টি mirror PR প্রতিটি Rank-1 queue-র
    পুরো সময় নিত। খোলা PR থাকলে আগের মতোই update (নতুন PR নয়); না থাকলে শেষ merge-এর `hours` ঘণ্টার মধ্যে নতুন PR
    খোলা হয় না — পরের পাবলিক push (window-এর পরে) বা nightly sweep (batching ছাড়া) জমা পরিবর্তন একসাথে আনে।
    অজানা/অপার্স্য সময় = defer নয় (sync কখনো হারায় না)। ফেরত: defer-এর কারণ, নয়তো ""।"""
    if hours <= 0 or open_pr.strip() or not last_merged_at.strip():
        return ""
    try:
        merged = datetime.fromisoformat(last_merged_at.strip().replace("Z", "+00:00"))
    except ValueError:
        return ""
    age = ((now or datetime.now(timezone.utc)) - merged).total_seconds() / 3600
    if 0 <= age < hours:
        return f"deferred: last mirror PR merged {age:.1f}h ago (batch window {hours:g}h; next push/nightly sweep)"
    return ""


def commit_and_pr(repo: Path, pathspec: str, branch: str, target_repo: str, title: str, body: str, dry: bool) -> str:
    if not run(repo, "git", "status", "--porcelain", "--", pathspec).strip():
        return "in-sync"
    if dry:
        return "would-commit"
    run(repo, "git", "checkout", "-B", branch)
    run(repo, "git", "add", "-A", "-f", "--", pathspec)
    # বাংলা মন্তব্য: git add-এর পর লাইন-এন্ডিং বা LFS নর্মালাইজেশনে staged diff শূন্য হলে খালি কমিট এড়িয়ে in-sync ফেরত দাও
    if not run(repo, "git", "diff", "--cached", "--name-only", "--", pathspec).strip():
        return "in-sync"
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
         allow_mass_delete: bool = False, dry: bool = False, require_base: bool = False,
         batch_hours: float = 0) -> str:
    mirror_root = repo_dir / MIRROR_DIR
    if direction == "pull":
        if not mirror_root.is_dir() and not allow_seed:
            return f"skipped: {MIRROR_DIR}/ not seeded yet (run once with --allow-seed via workflow_dispatch)"
        src_root, src_files = public_dir, {f for f in tracked_files(public_dir) if in_scope(f)}
        # dst MUST be scope-filtered exactly like src (W9 contract): with a raw
        # dst set, `deletes = dst - src` treats every MIRROR_SCOPE-excluded file
        # (src/**, src-tauri/**, public/** …) as "missing from source" and wipes
        # it — #2568 deleted 72 out-of-scope files this way. Out-of-scope dst
        # files are invisible to the sync: never copied, never deleted; changing
        # that is an explicit MIRROR_SCOPE (cross-repo contract) edit.
        dst_root, dst_files = mirror_root, {f for f in tracked_files(repo_dir, MIRROR_DIR) if in_scope(f)}
        git_root, pathspec, target, origin = repo_dir, MIRROR_DIR, PRIVATE_REPO, PUBLIC_REPO
    else:
        src_root, src_files = mirror_root, {f for f in tracked_files(repo_dir, MIRROR_DIR) if in_scope(f)}
        dst_root, dst_files = public_dir, {f for f in tracked_files(public_dir) if in_scope(f)}
        git_root, pathspec, target, origin = public_dir, ".", PUBLIC_REPO, PRIVATE_REPO
    copies, deletes = plan(src_root, src_files, dst_root, dst_files, preserve_materialized=direction == "pull")
    held: dict[str, str] = {}
    if (copies or deletes) and mirror_root.is_dir():
        points = sync_points(repo_dir, public_dir)
        if points:
            copies, deletes, held = three_way(src_root, dst_root, copies, deletes, public_dir, points)
            for rel, why in sorted(held.items()):
                print(f"::warning::mirror {direction}: held {rel} ({why} since the last sync) — not overwritten")
        elif require_base:
            raise MirrorRefused(f"{direction}: no sync base found — refusing a 2-way overwrite (race-unsafe)")
        else:
            print(f"::warning::mirror {direction}: no sync base — legacy 2-way sync (destination edits can be lost)")
    guard(direction, src_files, dst_files, deletes, allow_mass_delete=allow_mass_delete)
    if not copies and not deletes:
        return f"in-sync (held {len(held)})" if held else "in-sync"
    if dry:
        return f"would sync: copy={len(copies)} delete={len(deletes)}"
    if batch_hours > 0 and direction == "pull":
        common = ("gh", "pr", "list", "--repo", target, "--head", BRANCH[direction], "--limit", "1")
        open_pr = run(git_root, *common, "--state", "open", "--json", "number", "--jq", ".[0].number // empty", check=False)
        merged_at = run(git_root, *common, "--state", "merged", "--json", "mergedAt", "--jq", ".[0].mergedAt // empty",
                        check=False)
        if reason := batch_deferral(open_pr, merged_at, batch_hours):
            return reason
    dst_root.mkdir(parents=True, exist_ok=True)
    apply(src_root, dst_root, copies, deletes)
    sha = source_sha[:12] or "HEAD"
    # বাংলা মন্তব্য: supremeai-public-এর trusted_sync_identity regex `<owner>/<repo>@<sha>`
    # চায় — শুধু repo নাম নয়, পুরো `origin` (`Supremeai-bd/supremeai`) দিতে হবে।
    title = f"chore(mirror): sync from {origin}@{sha} {SKIP_TAG}"
    body = (
        f"Automated bi-directional mirror sync ({origin} → {target}).\n\n"
        f"- copied/updated: {len(copies)}\n- deleted: {len(deletes)}\n"
        f"- held (destination changed since the last sync — not overwritten): {len(held)}\n\n"
        f"`{SKIP_TAG}` = এই কমিট মিরর-বট এনেছে; উল্টো দিকে আবার সিঙ্ক হবে না (কনটেন্ট-সমতা চেকও আছে)।"
    )
    if held:
        # বাংলা: machine-readable — পরের সিঙ্ক এই ফাইলগুলোর base এই কমিট থেকে নেবে না (squash body-তেও থাকে)।
        body += "\n\n" + "\n".join(f"held-path: {rel}" for rel in sorted(held))
    return commit_and_pr(git_root, pathspec, BRANCH[direction], target, title, body, dry)


def evict_private_only(
    repo_dir: Path,
    public_dir: Path,
    *,
    source_sha: str = "",
    dry: bool = False,
) -> dict[str, str]:
    """1-way eviction (#2555): supremeai-public-এ private_only ফাইল ঢুকলে
    private repo-তে কপি করে এবং supremeai-public থেকে রিমুভ করে।"""
    if plan_diff_sync is None:
        raise MirrorRefused("repo_sync_router unavailable — cannot classify private_only paths")
    pub_files = sorted(tracked_files(public_dir))
    diff_plan = plan_diff_sync(pub_files, repo_side="public")
    evict_paths = list(diff_plan.evict_to_private_paths)
    if not evict_paths:
        return {"status": "clean", "evicted": "0"}
    if dry:
        return {"status": "would-evict", "evicted": str(len(evict_paths)), "paths": ",".join(evict_paths)}

    # বাংলা মন্তব্য (#2555): আগে private-এ নিরাপদে কপি, তারপর public থেকে ডিলিট (ডেটা লস শূন্য)।
    apply(public_dir, repo_dir, evict_paths, [])
    apply(public_dir, public_dir, [], evict_paths)

    sha = source_sha[:12] or "HEAD"
    file_list = "\n".join(f"- `{p}`" for p in evict_paths)
    priv_res = commit_and_pr(
        repo_dir,
        ".",
        "sync/evict-from-public",
        PRIVATE_REPO,
        f"chore(sync): import {len(evict_paths)} private_only file(s) from {PUBLIC_REPO}@{sha} {SKIP_TAG}",
        f"Automated 1-way eviction (#2555): imported `private_only` files from `{PUBLIC_REPO}`:\n\n{file_list}",
        dry=False,
    )
    pub_res = commit_and_pr(
        public_dir,
        ".",
        "sync/remove-private-only",
        PUBLIC_REPO,
        f"chore(sync): remove {len(evict_paths)} private_only file(s) moved to {PRIVATE_REPO} {SKIP_TAG}",
        f"Automated 1-way eviction (#2555): removed `private_only` files after moving to `{PRIVATE_REPO}`:\n\n{file_list}",
        dry=False,
    )
    return {"status": "evicted", "evicted": str(len(evict_paths)), "private": priv_res, "public": pub_res}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("direction", choices=["pull", "push", "check", "evict"])
    parser.add_argument("--repo-dir", default=".")
    parser.add_argument("--public-dir", required=True)
    parser.add_argument("--source-sha", default="")
    parser.add_argument("--allow-seed", action="store_true")
    parser.add_argument("--allow-mass-delete", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--batch-hours", type=float, default=0,
                        help="pull: open no new mirror PR within N hours of the last merged one (0 = off)")
    parser.add_argument("--require-base", action="store_true",
                        help="refuse when no sync base is found instead of a race-unsafe 2-way overwrite")
    args = parser.parse_args(argv)
    repo_dir, public_dir = Path(args.repo_dir).resolve(), Path(args.public_dir).resolve()
    try:
        if args.direction == "check":
            src_all = tracked_files(public_dir)
            dst_all = tracked_files(repo_dir, MIRROR_DIR)
            # বাংলা: scope-এর বাইরের ফাইল drift নয় — সেটা ইচ্ছাকৃত scope সিদ্ধান্ত।
            # কিন্তু scope-ভেতরে যেটা dst-এ আছে অথচ src-এ নেই, সেটা সত্যিই drift,
            # আর কেউ scope টাইট করলে এই সংখ্যাটাই প্রথমে বদলাবে।
            src_files = {r for r in src_all if in_scope(r)}
            dst_files = {r for r in dst_all if in_scope(r)}
            copies, deletes = plan(public_dir, src_files, repo_dir / MIRROR_DIR, dst_files)
            sc = scope_counts(dst_all)
            print(f"scope dirs: {', '.join(MIRROR_SCOPE)}")
            print(f"scope roots: {', '.join(MIRROR_ROOT_FILES)}")
            print(f"scope: {len(MIRROR_SCOPE)} pattern(s) | in_scope={sc['in_scope']} "
                  f"out_of_scope={sc['out_of_scope']} of {len(dst_all)} mirrored files")
            print(f"drift: copy={len(copies)} delete={len(deletes)}")
            for rel in (copies + deletes)[:50]:
                print(f"  {rel}")
            return 1 if copies or deletes else 0
        if args.direction == "evict":
            ev = evict_private_only(repo_dir, public_dir, source_sha=args.source_sha, dry=args.dry_run)
            print(f"mirror evict: {ev}")
            return 0
        result = sync(args.direction, repo_dir, public_dir, source_sha=args.source_sha, allow_seed=args.allow_seed,
                      allow_mass_delete=args.allow_mass_delete, dry=args.dry_run,
                      require_base=args.require_base, batch_hours=args.batch_hours)
    except MirrorRefused as exc:
        print(f"::error::mirror sync refused: {exc}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as exc:
        print(f"::error::mirror sync failed: {exc.cmd[:3]} → {exc.stderr.strip()[:300]}", file=sys.stderr)
        return 1
    if result.startswith("deferred"):
        print(f"::notice::mirror {args.direction}: {result}")
        return 0
    if result.startswith("skipped"):
        # বাংলা মন্তব্য (#1371): সিড না-হওয়া মিরর প্রতিটি সিঙ্ক নীরবে বাদ দিত (সবুজ চেক, কোনো কাজ নয়) —
        # এখন ::warning:: annotation, যাতে রান-সারাংশে স্পষ্ট দেখা যায়; exit 0 অক্ষত (সিড owner-সিদ্ধান্ত)।
        print(f"::warning::mirror {args.direction}: {result}")
        return 0
    print(f"mirror {args.direction}: {result}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
