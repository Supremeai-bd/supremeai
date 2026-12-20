#!/usr/bin/env python3
"""Diff-gated 4-zone repo sync router (SSOT: scripts/ci/repo_sync_manifest.yml).

বাংলা মন্তব্য (#2555): প্রতি পুশে অন্ধভাবে পুরো সিঙ্ক না চালিয়ে `git diff`-এর
পরিবর্তিত ফাইল দেখে সিদ্ধান্ত নেয়:
- যেকোনো রিপোতে `two_way` পাথে diff হলে → 2-way sync ট্রিগার।
- `supremeai-public`-এ `private_only` পাথে diff হলে → 1-way sync (public → private)
  এবং তারপর `supremeai-public` থেকে রিমুভ (eviction)।
- `public_only` বা `ignore_both` (বা প্রাইভেটে শুধু `private_only`) → no-op।
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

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


def load_sync_manifest(path: Path = DEFAULT_MANIFEST) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict) or data.get("schema") != "repo-sync-manifest/1":
        raise ValueError(f"Invalid repo sync manifest at {path}")
    return data


def _matches_any(rel_path: str, patterns: list[str]) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("./")
    for pat in patterns:
        p = pat.replace("\\", "/").lstrip("./")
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


def _is_two_way(rel_path: str, manifest: dict[str, Any], repo_side: str) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("./")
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
        path = raw.replace("\\", "/").strip().lstrip("./")
        if not path:
            continue
        if _matches_any(path, ignore_both):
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
