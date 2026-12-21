#!/usr/bin/env python3
"""Diff-gated 4-zone repo sync router (SSOT: ops/ci/repo_sync_manifest.yml).

বাংলা মন্তব্য (#2555): প্রতি পুশে অন্ধভাবে পুরো সিঙ্ক না চালিয়ে `git diff`-এর
পরিবর্তিত ফাইল দেখে সিদ্ধান্ত নেয়:
- যেকোনো রিপোতে `two_way` পাথে diff হলে → 2-way sync ট্রিগার।
- `supremeai-public`-এ `private_only` পাথে diff হলে → 1-way sync (public → private)
  এবং তারপর `supremeai-public` থেকে রিমুভ (eviction)।
- `public_only` বা `ignore_both` (বা প্রাইভেটে শুধু `private_only`) → no-op।
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ModuleNotFoundError:  # pragma: no cover - bare ubuntu-latest runner fallback
    yaml = None

DEFAULT_MANIFEST = Path(__file__).resolve().with_name("repo_sync_manifest.yml")


@dataclass(frozen=True)
class DiffSyncPlan:
    repo_side: str  # "private" | "public"
    trigger_two_way: bool
    trigger_one_way_evict: bool
    two_way_paths: tuple[str, ...] = field(default_factory=tuple)
    evict_to_private_paths: tuple[str, ...] = field(default_factory=tuple)
    ignored_paths: tuple[str, ...] = field(default_factory=tuple)

    @property
    def should_run(self) -> bool:
        return self.trigger_two_way or self.trigger_one_way_evict


def _parse_simple_manifest_fallback(text: str) -> dict[str, Any]:
    """Stdlib-only fallback parser for repo_sync_manifest.yml on bare CI runners."""
    data: dict[str, Any] = {}
    section: str | None = None
    subsection: str | None = None
    for raw_line in text.splitlines():
        stripped = raw_line.split("#", 1)[0].rstrip()
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        line = stripped.strip()
        if indent == 0 and ":" in line:
            key, val = line.split(":", 1)
            key, val = key.strip(), val.strip().strip('"').strip("'")
            subsection = None
            if val:
                data[key] = val
                section = None
            else:
                # nested dict zones (two_way, unsynced — Phase 2 #2371) vs list zones
                data[key] = {} if key in ("two_way", "unsynced") else []
                section = key
        elif indent == 2 and section and line.endswith(":") and isinstance(data.get(section), dict):
            subsection = line[:-1].strip()
            data[section][subsection] = []
        elif line.startswith("- ") and section:
            item = line[2:].strip().strip('"').strip("'")
            if subsection and isinstance(data.get(section), dict) and subsection in data[section]:
                data[section][subsection].append(item)
            elif isinstance(data.get(section), list):
                data[section].append(item)
    return data


def load_sync_manifest(path: Path = DEFAULT_MANIFEST) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text) if yaml is not None else _parse_simple_manifest_fallback(text)
    if not isinstance(data, dict) or data.get("schema") != "repo-sync-manifest/1":
        raise ValueError(f"Invalid repo sync manifest at {path}")
    return data


def _norm_rel(value: str) -> str:
    """Slash-normalize and strip a literal `./` prefix ONLY.

    Public #1149 parity: the old `.lstrip("./")` also ate the leading dot of
    dotfiles (`.prettierrc.json` → `prettierrc.json`), so manifest-declared
    `two_way` dotfiles never matched their membership check.
    """
    v = value.replace("\\", "/").strip()
    while v.startswith("./"):
        v = v[2:]
    return v


def _matches_any(rel_path: str, patterns: list[str]) -> bool:
    norm = _norm_rel(rel_path)
    for pat in patterns:
        p = _norm_rel(pat)
        if p.endswith("/**"):
            prefix = p[:-3]
            if norm == prefix or norm.startswith(prefix + "/"):
                return True
        if p.startswith("**/") and p.endswith("/**"):
            segment = p[3:-3]
            if f"/{segment}/" in f"/{norm}/":
                return True
        if fnmatch.fnmatch(norm, p):
            return True
    return False


def _match_unsynced(rel_path: str, manifest: dict[str, Any]) -> bool:
    """Phase 2 (#2371): `unsynced` — engine/evictor never touches it (both sides valid).

    Both sides use `_norm_rel` (dot-preserving) — `.patches` matches
    `.patches/...` exactly, and dotfiles keep their leading dot.
    """
    uns = manifest.get("unsynced") or {}
    if isinstance(uns, dict):
        norm = _norm_rel(rel_path)
        for d in uns.get("dirs") or []:
            d_norm = _norm_rel(str(d))
            if norm == d_norm or norm.startswith(d_norm + "/"):
                return True
        return norm in {_norm_rel(str(f)) for f in uns.get("files") or []}
    if isinstance(uns, list):
        return _matches_any(rel_path, [str(x) for x in uns])
    return False


def _is_two_way(rel_path: str, manifest: dict[str, Any], repo_side: str) -> bool:
    norm = _norm_rel(rel_path)
    mirror_root = str(manifest.get("private_mirror_root") or "public-mirror").strip("/")
    if repo_side == "private":
        if not norm.startswith(mirror_root + "/"):
            return False
        inner = norm[len(mirror_root) + 1 :]
    else:
        inner = norm

    tw = manifest.get("two_way") or {}
    dirs = [str(d).strip("/") for d in (tw.get("dirs") or [])]
    files = {str(f).strip("/") for f in (tw.get("files") or [])}
    if inner in files:
        return True
    return any(inner == d or inner.startswith(d + "/") for d in dirs)


def plan_diff_sync(
    changed_files: list[str],
    *,
    repo_side: str,
    manifest: dict[str, Any] | None = None,
) -> DiffSyncPlan:
    """Classify changed files from `git diff --name-only` into sync actions."""
    if repo_side not in {"private", "public"}:
        raise ValueError(f"repo_side must be 'private' or 'public', got {repo_side!r}")
    cfg = manifest if manifest is not None else load_sync_manifest()
    ignore_both = list(cfg.get("ignore_both") or [])
    public_only = list(cfg.get("public_only") or [])
    private_only = list(cfg.get("private_only") or [])

    two_way_hits: list[str] = []
    evict_hits: list[str] = []
    ignored_hits: list[str] = []

    for raw in changed_files:
        path = _norm_rel(raw)
        if not path:
            continue
        if _matches_any(path, ignore_both):
            ignored_hits.append(path)
            continue
        # unsynced before public_only/private_only (same order as path_zone_inventory)
        if _match_unsynced(path, cfg):
            ignored_hits.append(path)
            continue
        if repo_side == "public" and _matches_any(path, public_only):
            ignored_hits.append(path)
            continue
        if repo_side == "public" and _matches_any(path, private_only):
            evict_hits.append(path)
            continue
        if _is_two_way(path, cfg, repo_side):
            two_way_hits.append(path)
        else:
            ignored_hits.append(path)

    return DiffSyncPlan(
        repo_side=repo_side,
        trigger_two_way=bool(two_way_hits),
        trigger_one_way_evict=bool(evict_hits),
        two_way_paths=tuple(sorted(set(two_way_hits))),
        evict_to_private_paths=tuple(sorted(set(evict_hits))),
        ignored_paths=tuple(sorted(set(ignored_hits))),
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for CI workflows (`_ci-mirror-sync.yml`)."""
    parser = argparse.ArgumentParser(description="Diff-gated 4-zone repo sync router")
    parser.add_argument("--repo-side", choices=("private", "public"), required=True)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--github-output", type=Path, default=None)
    parser.add_argument("--files", nargs="*", default=None, help="Changed file paths (or read from stdin)")
    args = parser.parse_args(argv)

    changed = list(args.files) if args.files is not None else [line.strip() for line in sys.stdin if line.strip()]
    plan = plan_diff_sync(changed, repo_side=args.repo_side, manifest=load_sync_manifest(args.manifest))

    direction = ""
    if args.repo_side == "private" and plan.trigger_two_way:
        direction = "push"
    elif args.repo_side == "public" and plan.should_run:
        direction = "pull"

    if args.github_output is not None:
        with open(args.github_output, "a", encoding="utf-8") as out:
            out.write(f"direction={direction}\n")
            out.write(f"trigger_two_way={str(plan.trigger_two_way).lower()}\n")
            out.write(f"trigger_one_way_evict={str(plan.trigger_one_way_evict).lower()}\n")
            out.write(f"evict_paths={','.join(plan.evict_to_private_paths)}\n")

    print(
        json.dumps(
            {
                "repo_side": plan.repo_side,
                "direction": direction,
                "trigger_two_way": plan.trigger_two_way,
                "trigger_one_way_evict": plan.trigger_one_way_evict,
                "two_way_count": len(plan.two_way_paths),
                "evict_count": len(plan.evict_to_private_paths),
                "ignored_count": len(plan.ignored_paths),
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
