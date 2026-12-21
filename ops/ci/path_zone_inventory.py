#!/usr/bin/env python3
"""Path zone inventory — প্রতিটি tracked path ঠিক একটি manifest zone-এ classify করে (Phase 1, Refs #2371)।

Read-only by construction: টুল শুধু পড়ে, report করে — কোনো write/delete নেই
(no-delete dry run নিজেই)। নতুন unclassified/side-conflict path পেলে guard
mode fail করে; baseline শুধু shrink হবে (dated, license KNOWN_DRIFTS pattern)।

Usage:
    python ops/ci/path_zone_inventory.py --side private                 # local git ls-files
    python ops/ci/path_zone_inventory.py --side public --paths-file p.json
    python ops/ci/path_zone_inventory.py --side private --guard         # baseline ratchet
    python ops/ci/path_zone_inventory.py --side private --report r.json # JSON evidence

Exit codes: 0 = ok (inventory) / guard green; 1 = guard: new gap or baseline grew;
2 = usage/config error.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = ROOT / "ops" / "ci" / "repo_sync_manifest.yml"
DEFAULT_BASELINE = ROOT / "config" / "ci" / "path_zone_gaps.baseline.json"
MIRROR_PREFIX = "public-mirror/"

EXIT_OK = 0
EXIT_GUARD = 1
EXIT_USAGE = 2


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        import yaml  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise SystemExit(f"PyYAML required to read {path}: {exc}") from exc
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "two_way" not in data:
        raise SystemExit(f"manifest schema mismatch: {path}")
    return data


def tracked_paths(repo_root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=repo_root, capture_output=True, text=True, check=True
    )
    return [ln for ln in out.stdout.splitlines() if ln.strip()]


_GLOB_CACHE: dict[str, Any] = {}


def _glob_re(pattern: str):
    """Minimal globstar: `**` = any incl. `/`, `*`/`?` = within one segment."""
    cached = _GLOB_CACHE.get(pattern)
    if cached is None:
        out: list[str] = []
        i = 0
        while i < len(pattern):
            if pattern.startswith("**/", i):
                out.append("(?:.*/)?")
                i += 3
            elif pattern.startswith("**", i):
                out.append(".*")
                i += 2
            elif pattern[i] == "*":
                out.append("[^/]*")
                i += 1
            elif pattern[i] == "?":
                out.append("[^/]")
                i += 1
            else:
                out.append(re.escape(pattern[i]))
                i += 1
        cached = re.compile("^" + "".join(out) + "$")
        _GLOB_CACHE[pattern] = cached
    return cached


def _match_glob(path: str, pattern: str) -> bool:
    # non-glob: exact file OR anything under that dir/
    if not any(ch in pattern for ch in "*?["):
        return path == pattern or path.startswith(pattern + "/")
    # glob: full-path globstar match (`a/**` also covers `a` itself)
    if _glob_re(pattern).match(path):
        return True
    if pattern.endswith("/**") and path == pattern[:-3]:
        return True
    return False


def _match_two_way(path: str, manifest: dict[str, Any]) -> bool:
    tw = manifest.get("two_way") or {}
    for d in tw.get("dirs") or []:
        if path == d or path.startswith(str(d) + "/"):
            return True
    for f in tw.get("files") or []:
        if path == f:
            return True
    return False


def classify(path: str, side: str, manifest: dict[str, Any]) -> dict[str, str]:
    """একটিমাত্র ফলাফল: zone + gap-kind (ok | unclassified | side_conflict).

    - ignore_both: দুই পাশেই প্রযোজ্য।
    - unsynced: engine কখনো sync করে না — দুই পাশেই বৈধ, drift প্রত্যাশিত (Phase 2)।
    - two_way: public-পাশে root path; private-পাশে `public-mirror/` strip করে
      (private raw two_way dir = ok — docs/-এর মতো canonical private content
      একই নামে থাকতে পারে; অসম্ভব raw dirs root_layout_guard বন্ধ রাখে)।
    - public_only: শুধু public-পাশে valid; private raw path মিললে side_conflict।
    - private_only: শুধু private-পাশে valid; public path মিললে side_conflict
      (e.g. public-এর `ops/` D1-এর পরও private_only পড়ে — Phase 2 contract)।
    """
    for pat in manifest.get("ignore_both") or []:
        if _match_glob(path, str(pat)):
            return {"zone": "ignore_both", "gap": "ok"}

    mirrored = False
    core = path
    if side == "private" and path.startswith(MIRROR_PREFIX):
        mirrored = True
        core = path[len(MIRROR_PREFIX):]
        if not core:
            return {"zone": "unclassified", "gap": "unclassified"}

    if _match_two_way(core, manifest):
        # Private may keep its OWN same-named dir beside the mirror copy (docs/
        # is canonical private content AND a mirror-synced public dir). The
        # impossible-raw dirs (src/, functions/, …) are blocked upstream by
        # root_layout_guard's canonical-roots allowlist — not here.
        return {"zone": "two_way", "gap": "ok"}

    # Phase 2: `unsynced` — engine never syncs it, so BOTH sides are valid and
    # drift is expected (no side_conflict, no gap).
    uns = manifest.get("unsynced") or {}
    if any(core == str(d) or core.startswith(str(d) + "/") for d in uns.get("dirs") or []):
        return {"zone": "unsynced", "gap": "ok"}
    if core in {str(f) for f in uns.get("files") or []}:
        return {"zone": "unsynced", "gap": "ok"}

    for pat in manifest.get("public_only") or []:
        if _match_glob(core, str(pat)):
            if side == "public":
                return {"zone": "public_only", "gap": "ok"}
            if mirrored:
                # mirror-এর public_only কপি = pull-এর ফল, বৈধ (docs/.github-এর মতো
                # undeclared নয় — এখানে declared public_only mirror = ok)।
                return {"zone": "public_only", "gap": "ok"}
            return {"zone": "public_only", "gap": "side_conflict"}

    for pat in manifest.get("private_only") or []:
        if _match_glob(core, str(pat)):
            if side == "private":
                return {"zone": "private_only", "gap": "ok"}
            return {"zone": "private_only", "gap": "side_conflict"}

    return {"zone": "unclassified", "gap": "unclassified"}


def gap_key(path: str) -> str:
    """Baseline granularity: top-level group (public-mirror-এর জন্য দুই সেগমেন্ট),
    root files প্রতিটি আলাদা key। Per-path baseline হলে প্রতিটি নতুন tests/ docs/
    ফাইল CI fail করত (Phase-2 পর্যন্ত dev block) — group-level ratchet = নতুন
    unclassified CLASS এ fail করে, ভেতরের নতুন file চলতে দেয়।"""
    if "/" not in path:
        return f"<root>/{path}"
    parts = path.split("/")
    if parts[0] == "public-mirror" and len(parts) >= 3:
        return "/".join(parts[:2])
    return parts[0]


def inventory(paths: list[str], side: str, manifest: dict[str, Any]) -> dict[str, Any]:
    zones: dict[str, int] = {}
    unclassified: list[str] = []
    side_conflict: list[str] = []
    for p in sorted(paths):
        res = classify(p, side, manifest)
        zones[res["zone"]] = zones.get(res["zone"], 0) + 1
        if res["gap"] == "unclassified":
            unclassified.append(p)
        elif res["gap"] == "side_conflict":
            side_conflict.append(p)
    keys = sorted({gap_key(p) for p in unclassified + side_conflict})
    return {
        "side": side,
        "total": len(paths),
        "zones": dict(sorted(zones.items())),
        "gaps": {
            "unclassified": unclassified,
            "side_conflict": side_conflict,
            "gap_keys": keys,
        },
    }


def load_baseline(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def guard(report: dict[str, Any], baseline: dict[str, Any] | None) -> tuple[int, str]:
    """Group-key ratchet: current gap-keys ঠিক baseline-এর সমান হতে হবে।
    নতুন key = fail (নতুন unclassified শ্রেণি); key কমে গেলে baseline shrink বাধ্যতামূলক
    (শুধু কমবে, কখনো বাড়বে না — license KNOWN_DRIFTS pattern)।"""
    side = report["side"]
    current = report["gaps"]["gap_keys"]
    if baseline is None:
        return EXIT_GUARD, (
            f"baseline missing: {DEFAULT_BASELINE} — inventory first, then commit the "
            "dated baseline (never add entries ad-hoc)."
        )
    base = baseline.get(side) or []
    new = [k for k in current if k not in base]
    fixed = [k for k in base if k not in current]
    if new:
        return EXIT_GUARD, (
            f"[path-zone] NEW unclassified group(s) on {side}: "
            f"{', '.join(new[:10])}{'…' if len(new) > 10 else ''} — classify via the "
            "manifest (Phase 2 contract) or, if truly zone-less by design, extend "
            "repo_sync_manifest.yml in the same PR (owner-approved)."
        )
    if fixed:
        return EXIT_GUARD, (
            f"[path-zone] baseline SHRINK required ({side}): now-classified group(s) "
            f"still baselined: {', '.join(fixed[:10])}{'…' if len(fixed) > 10 else ''} — "
            "delete them from config/ci/path_zone_gaps.baseline.json (shrink-only)."
        )
    return EXIT_OK, f"[path-zone] PASS: {side} gap groups == dated baseline ({len(base)} keys)."


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Classify tracked paths into manifest zones (read-only).")
    ap.add_argument("--side", choices=["private", "public"], required=True)
    ap.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    ap.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    ap.add_argument("--paths-file", type=Path, help="JSON array of paths (external repo tree); default = local git ls-files")
    ap.add_argument("--report", type=Path, help="write full JSON report here")
    ap.add_argument("--guard", action="store_true", help="baseline ratchet (unclassified = fail)")
    args = ap.parse_args(argv)

    try:
        manifest = load_manifest(args.manifest)
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return EXIT_USAGE

    if args.paths_file:
        paths = json.loads(args.paths_file.read_text(encoding="utf-8"))
        if not isinstance(paths, list):
            print("--paths-file must contain a JSON array", file=sys.stderr)
            return EXIT_USAGE
    else:
        paths = tracked_paths(ROOT)

    report = inventory(paths, args.side, manifest)

    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    summary = (
        f"[path-zone] {args.side}: total={report['total']} "
        f"zones={report['zones']} "
        f"gaps: unclassified={len(report['gaps']['unclassified'])} "
        f"side_conflict={len(report['gaps']['side_conflict'])}"
    )
    print(summary)

    if args.guard:
        code, msg = guard(report, load_baseline(args.baseline))
        print(msg)
        return code
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
