#!/usr/bin/env python3
"""Build a read-only, pinned Git-tree inventory for the Public S/K snapshot.

This reports differences, not an authorization to copy, delete, sync, or deploy.
It does not inspect blob contents for secrets or validate knowledge packet schemas.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess  # nosec B404 - static list-argv git read-only inventory, shell=False
from collections import Counter
from pathlib import Path

# বাংলা: পরম পথে git (shutil.which) — PATH-হাইজ্যাক ও B607 দুটোই বন্ধ; না মিললে নাম-ফলব্যাক।
_GIT = shutil.which("git") or "git"

KNOWLEDGE = "knowledge-share/"
MIRROR = "public-mirror/"
INBOX = "knowledge-inbox/public/"
MAX_PACKET_BYTES = 64_000


def git(repo: Path, *args: str) -> bytes:
    return subprocess.run(  # nosec B603 - static list-argv git read-only inventory, shell=False
        [_GIT, "-C", str(repo), *args], check=True, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ).stdout


def commit(repo: Path, rev: str) -> str:
    # A revision must resolve to a commit; no working-tree content is read.
    return git(repo, "rev-parse", "--verify", "--end-of-options", rev + "^{commit}").decode("ascii").strip()


def entries(repo: Path, sha: str) -> dict[str, dict]:
    raw = git(repo, "ls-tree", "-rz", "-l", "--full-tree", sha)
    result = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        meta, raw_path = record.split(b"\t", 1)
        mode, objtype, oid, size = meta.decode("ascii").split()
        # Refuse undecodable names instead of silently changing paths.
        path = raw_path.decode("utf-8", "strict")
        result[path] = {"mode": mode, "type": objtype, "oid": oid,
                        "bytes": int(size) if size != "-" else None}
    return result


def compare(old: dict | None, new: dict | None) -> str:
    if old is None:
        return "public_only"
    if new is None:
        return "core_only"
    if (old["mode"], old["type"], old["oid"]) == (new["mode"], new["type"], new["oid"]):
        return "identical"
    return "divergent"


def inventory(core_dir: Path, public_dir: Path, core_rev: str, public_rev: str) -> dict:
    core_format = git(core_dir, "rev-parse", "--show-object-format").strip()
    public_format = git(public_dir, "rev-parse", "--show-object-format").strip()
    if core_format != public_format:
        raise ValueError("cannot compare object IDs across different Git object formats")
    core_sha, public_sha = commit(core_dir, core_rev), commit(public_dir, public_rev)
    core, public = entries(core_dir, core_sha), entries(public_dir, public_sha)
    rows = []
    for source, meta in sorted(public.items()):
        knowledge = source.startswith(KNOWLEDGE)
        rel = source[len(KNOWLEDGE):] if knowledge else source
        dest = (INBOX if knowledge else MIRROR) + rel
        old = core.get(dest)
        flags = []
        if meta["type"] != "blob" or meta["mode"] not in ("100644", "100755"):
            flags.append("unsupported_git_type_or_mode")
        if knowledge:
            if "/" in rel or not rel.endswith(".json"):
                flags.append("knowledge_not_flat_json")
            if meta["mode"] != "100644":
                flags.append("knowledge_not_regular_nonexecutable")
            if meta["bytes"] is None or meta["bytes"] > MAX_PACKET_BYTES:
                flags.append("knowledge_size_unverified_or_over_limit")
        # Parent/child conflicts matter even when exact target paths differ.
        parts = dest.split("/")
        if any("/".join(parts[:i]) in core for i in range(1, len(parts))):
            flags.append("core_parent_is_file")
        if any(p.startswith(dest + "/") for p in core):
            flags.append("core_target_is_directory")
        rows.append({"source": source, "destination": dest,
                     "lane": "knowledge" if knowledge else "studio_candidate",
                     "public": meta, "core": old, "comparison": compare(old, meta),
                     "flags": flags, "disposition": "review_required"})
    # Only compare files in the relevant existing Core projection, never all of Core.
    targets = {r["destination"] for r in rows}
    extras = [{"path": p, **v} for p, v in sorted(core.items())
              if (p.startswith(MIRROR) or p.startswith(INBOX)) and p not in targets]
    counts = Counter(r["comparison"] for r in rows)
    counts.update({"public_files": len(rows), "core_only": len(extras),
                   "flagged_public_files": sum(bool(r["flags"]) for r in rows),
                   "knowledge_files": sum(r["lane"] == "knowledge" for r in rows)})
    return {"schema": 1, "core_sha": core_sha, "public_sha": public_sha,
            "status": "inventory_only_not_authorization", "counts": dict(counts),
            "limitations": ["no content secret scan", "no knowledge schema or UTF-8 validation",
                            "no LFS payload validation", "no ownership approval",
                            "no composed parity or build verification"],
            "files": rows, "core_only": extras}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core-dir", type=Path, required=True)
    parser.add_argument("--public-dir", type=Path, required=True)
    parser.add_argument("--core-rev", default="HEAD")
    parser.add_argument("--public-rev", default="HEAD")
    args = parser.parse_args()
    try:
        report = inventory(args.core_dir, args.public_dir, args.core_rev, args.public_rev)
    except (subprocess.CalledProcessError, UnicodeError, OSError, ValueError) as exc:
        parser.exit(2, f"inventory unavailable: {exc}\n")
    print(json.dumps(report, ensure_ascii=True, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
