#!/usr/bin/env python3
"""Composed public-root parity gate — canonical-folder migration plan §6.6/§6.7।

বাংলা মন্তব্য: Public root-এর একমাত্র invariant হলো composed tree parity —

    S = git tree of  PRIVATE_SHA:public-mirror           (Studio lane, two-way)
    K = git tree of  PRIVATE_SHA:knowledge-inbox/public  (Knowledge lane, one-way)
    P = git tree of  PUBLIC_SHA^{tree}

    assert S has NO top-level "knowledge-share" entry    (S/K overlap guard)
    E = git mktree(root entries of S + ["040000 tree K\\tknowledge-share"])
    assert E == P                                        (composed parity)

Empty K-এর ক্ষেত্রে git empty-directory semantics অনুযায়ী `knowledge-share` entry
omit হয় — তখন Public root-ও `knowledge-share`-বিহীন হলেই IN_SYNC। Symlink
(120000) ও gitlink/submodule (160000) entry দুই দিকে অভিন্ন থাকলেও fail-closed
violation — parity কখনো "green" নয় (migration plan §6.3: symlink/gitlink/binary
reject)।

Exit codes (honest, fail-closed):
    0  IN_SYNC      — pinned pair-এ composed parity সত্য, violation নেই
    1  DRIFT        — parity ভাঙা (missing/extra/changed/mode/overlap/violation)
    2  UNAVAILABLE  — যাচাই করা গেল না; ভান করা pass নয় (fail-closed)

`--warn-only` হলে DRIFT-ও exit 0 দেয় (migration window-এ PUBLIC_PARITY_FAIL_OPEN
downgrade, MESH_PARITY_FAIL_OPEN-এর একই প্যাটার্ন) — কিন্তু UNAVAILABLE তখনও exit 2।
Stdlib-only; offline — দুটি local git checkout থেকেই পড়ে, কোনো network call নেই।
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

MIRROR_SUBDIR = "public-mirror"
KNOWLEDGE_SUBDIR = "knowledge-inbox/public"
KNOWLEDGE_ROOT_NAME = "knowledge-share"
#: বাংলা মন্তব্য: symlink ও gitlink/submodule mode — দুই দিকে অভিন্ন হলেও fail-closed reject।
_INVALID_MODES = frozenset({"120000", "160000"})

STATUS_IN_SYNC = "IN_SYNC"
STATUS_DRIFT = "DRIFT"
STATUS_UNAVAILABLE = "UNAVAILABLE"


class ParityUnavailable(RuntimeError):
    """যাচাই করা গেল না — সৎ UNAVAILABLE, ভান করা pass নয়।"""


def _git(repo: Path, *args: str, stdin: str | None = None) -> str:
    """check=True git plumbing call; stdout দেয়, stderr চুপ করে যায় না।"""
    proc = subprocess.run(  # nosec B603 B607 - fixed-argv git plumbing call, shell=False
        ["git", "-C", str(repo), *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return proc.stdout


def _resolve_tree(repo: Path, rev: str) -> str | None:
    """`rev` (যেমন `<sha>:<path>` বা `<sha>^{tree}`) থেকে tree SHA — না পেলে None।

    বাংলা মন্তব্য: `<sha>:<path>`-এ আলাদা `^{tree}` সাফিক্স অবৈধ (rev-parse rc=1) —
    তাই peel/পাথ-সাফিক্স দুটোই caller পূর্ণ rev-স্ট্রিং-এ বসায়; এখানে শুধু resolve।
    """
    try:
        out = _git(repo, "rev-parse", "--verify", "--quiet", rev)
    except subprocess.CalledProcessError:
        return None
    sha = out.strip()
    return sha or None


def _resolve_commit(repo: Path, rev: str) -> str:
    """rev → পূর্ণ 40-হাইফেক্স commit SHA (pinned-pair receipt-এর জন্য)।"""
    return _git(repo, "rev-parse", "--verify", rev).strip()


def _ls_tree(repo: Path, treeish: str) -> list[tuple[str, str, str, str]]:
    """এক স্তরের ls-tree entries: [(mode, type, sha, name), ...]।"""
    entries: list[tuple[str, str, str, str]] = []
    for line in _git(repo, "ls-tree", treeish).splitlines():
        if not line.strip():
            continue
        meta, name = line.split("\t", 1)
        mode, otype, sha = meta.split()
        entries.append((mode, otype, sha, name))
    return entries


def _ls_tree_recursive(repo: Path, treeish: str, prefix: str = "") -> dict[str, tuple[str, str]]:
    """`ls-tree -r` → {path: (mode, blob_sha)}; prefix জুড়ে Lane K mount পাথ বানায়।"""
    listing: dict[str, tuple[str, str]] = {}
    for line in _git(repo, "ls-tree", "-r", treeish).splitlines():
        if not line.strip():
            continue
        meta, name = line.split("\t", 1)
        mode, _otype, sha = meta.split()
        listing[f"{prefix}{name}"] = (mode, sha)
    return listing


def _tree_sort_key(entry: tuple[str, str, str, str]) -> str:
    """git tree sort convention — directory নামের পরে `/` ধরে sort হয়।"""
    mode, _otype, _sha, name = entry
    return f"{name}/" if mode == "040000" else name


def build_report(
    private_dir: Path,
    public_dir: Path,
    private_rev: str,
    public_rev: str,
    max_report: int = 50,
) -> dict[str, Any]:
    """Pinned pair-এ composed parity যাচাই করে সম্পূর্ণ রিপোর্ট দেয়।

    Raises: ParityUnavailable — pinned SHA/tree না মিললে বা git plumbing ব্যর্থ হলে
    (compose-ই করা যাচ্ছে না = UNAVAILABLE, কখনো ভান করা pass নয়)।
    """
    violations: list[str] = []

    private_sha = _resolve_commit(private_dir, private_rev)
    public_sha = _resolve_commit(public_dir, public_rev)

    s_tree = _resolve_tree(private_dir, f"{private_sha}:{MIRROR_SUBDIR}")
    if s_tree is None:
        raise ParityUnavailable(f"{MIRROR_SUBDIR}/ tree missing at private {private_sha}")

    s_entries = _ls_tree(private_dir, s_tree)
    # বাংলা: S/K overlap guard — Studio tree-এর ভেতরে top-level knowledge-share কখনো নয়।
    if any(name == KNOWLEDGE_ROOT_NAME for _m, _t, _s, name in s_entries):
        violations.append(f"{MIRROR_SUBDIR}/{KNOWLEDGE_ROOT_NAME} present — Studio lane must not contain the Knowledge mount")

    # বাংলা: K না থাকা legitimate (Phase 1-এর আগে) — empty-K omission semantics।
    k_tree = _resolve_tree(private_dir, f"{private_sha}:{KNOWLEDGE_SUBDIR}")
    composed_entries = list(s_entries)
    if k_tree is not None:
        composed_entries.append(("040000", "tree", k_tree, KNOWLEDGE_ROOT_NAME))
    composed_entries.sort(key=_tree_sort_key)
    mktree_stdin = "".join(f"{mode} {otype} {sha}\t{name}\n" for mode, otype, sha, name in composed_entries)
    e_tree = _git(private_dir, "mktree", stdin=mktree_stdin).strip()

    p_tree = _resolve_tree(public_dir, f"{public_sha}^{{tree}}")
    if p_tree is None:
        raise ParityUnavailable(f"public root tree missing at public {public_sha}")

    s_listing = _ls_tree_recursive(private_dir, s_tree)
    k_listing = _ls_tree_recursive(private_dir, k_tree, prefix=f"{KNOWLEDGE_ROOT_NAME}/") if k_tree else {}
    composed_listing = {**s_listing, **k_listing}
    p_listing = _ls_tree_recursive(public_dir, p_tree)

    # বাংলা: invalid entry mode — দুই দিকে অভিন্ন symlink/gitlink থাকলেও fail-closed violation।
    for side, listing in (("composed", composed_listing), ("public", p_listing)):
        for path, (mode, _sha) in sorted(listing.items()):
            if mode in _INVALID_MODES:
                violations.append(f"{side} side entry {path} has invalid mode {mode} (symlink/gitlink)")

    # বাংলা: missing = private compose-এ আছে কিন্তু public root-এ নেই; extra = public-এ
    # আছে কিন্তু expected compose-এ নেই (unowned public root file)।
    missing = sorted(p for p in composed_listing if p not in p_listing)
    extra = sorted(p for p in p_listing if p not in composed_listing)
    changed = sorted(
        p for p in composed_listing if p in p_listing and composed_listing[p][1] != p_listing[p][1]
    )
    mode_changed = sorted(
        p
        for p in composed_listing
        if p in p_listing and composed_listing[p][1] == p_listing[p][1] and composed_listing[p][0] != p_listing[p][0]
    )

    in_sync = e_tree == p_tree and not violations
    return {
        "status": STATUS_IN_SYNC if in_sync else STATUS_DRIFT,
        "private_sha": private_sha,
        "public_sha": public_sha,
        "trees": {"S": s_tree, "K": k_tree, "E": e_tree, "P": p_tree},
        "counts": {
            "composed_files": len(composed_listing),
            "public_files": len(p_listing),
            "missing": len(missing),
            "extra": len(extra),
            "changed": len(changed),
            "mode_changed": len(mode_changed),
        },
        "violations": violations,
        "drift_paths": {
            "missing": missing[:max_report],
            "extra": extra[:max_report],
            "changed": changed[:max_report],
            "mode_changed": mode_changed[:max_report],
        },
        "truncated": (len(missing) + len(extra) + len(changed) + len(mode_changed)) > max_report,
    }


def _emit(report: dict[str, Any], as_json: bool) -> None:
    """মানুষ-পাঠযোগ্য summary (JSON মোডে stderr, নইলে stdout) + ঐচ্ছিক JSON (stdout)।"""
    stream = sys.stderr if as_json else sys.stdout
    if report["status"] == STATUS_UNAVAILABLE:
        print(f"[composed-parity] status=UNAVAILABLE error={report.get('error', '')}", file=stream)
    else:
        c = report["counts"]
        print(
            f"[composed-parity] status={report['status']} "
            f"private={report['private_sha'][:12]} public={report['public_sha'][:12]} "
            f"E={report['trees']['E'][:12]} P={report['trees']['P'][:12]} "
            f"composed_files={c['composed_files']} public_files={c['public_files']} "
            f"missing={c['missing']} extra={c['extra']} changed={c['changed']} mode_changed={c['mode_changed']}",
            file=stream,
        )
        for item in report["violations"]:
            print(f"  VIOLATION {item}", file=stream)
        for kind in ("missing", "extra", "changed", "mode_changed"):
            for path in report["drift_paths"][kind]:
                print(f"  {kind.upper()}: {path}", file=stream)
        if report.get("truncated"):
            print("  (drift list truncated — run with a larger --max-report for the full set)", file=stream)
    if as_json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Composed public-root parity gate (migration plan §6.6/§6.7)")
    parser.add_argument("--private-dir", default=".", help="private (supremeai) git checkout")
    parser.add_argument("--public-dir", required=True, help="public (supremeai-public) git checkout")
    parser.add_argument("--private-sha", default="HEAD", help="pinned private merged-main SHA (default HEAD)")
    parser.add_argument("--public-sha", default="HEAD", help="pinned public merged-main SHA (default HEAD)")
    parser.add_argument("--json", action="store_true", help="machine-readable JSON to stdout (human summary to stderr)")
    parser.add_argument("--warn-only", action="store_true", help="DRIFT-ও exit 0 (migration window); UNAVAILABLE তখনও exit 2")
    parser.add_argument("--max-report", type=int, default=50, help="প্রতি drift-শ্রেণিতে রিপোর্টের সর্বোচ্চ path")
    args = parser.parse_args(argv)

    private_dir = Path(args.private_dir).resolve()
    public_dir = Path(args.public_dir).resolve()
    try:
        report = build_report(private_dir, public_dir, args.private_sha, args.public_sha, args.max_report)
    except (ParityUnavailable, subprocess.CalledProcessError, OSError) as exc:
        report = {"status": STATUS_UNAVAILABLE, "error": str(exc)}
        _emit(report, args.json)
        print(f"::error::composed parity UNAVAILABLE — {exc}", file=sys.stderr)
        return 2

    _emit(report, args.json)
    if report["status"] == STATUS_IN_SYNC:
        print("::notice::composed parity IN_SYNC for the pinned pair", file=sys.stderr)
        return 0
    if args.warn_only:
        print("::warning::composed parity DRIFT (warn-only, migration window) — production promotion still requires IN_SYNC", file=sys.stderr)
        return 0
    print("::error::composed parity DRIFT — production promotion blocked (migration plan §6.7)", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
