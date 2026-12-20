"""Content-addressed cache for the duplicate guard's *baseline* jscpd scans (P3).

বাংলা: duplicate gate প্রতি PR-এ দুই pass × (current + baseline) = ৪টি jscpd scan চালায়। baseline
শুধু base commit-এর ফল — একই base SHA-তে প্রতিটি PR run/rerun একই উত্তর আবার গণনা করত। এখানে
baseline-এর কাঁচা clone list (test-filter-এর আগে) key করে রাখি:

    key = sha256(schema, base commit SHA, pass kind, min-lines, min-tokens, similarity, ignore,
                 pinned jscpd spec, guard-engine source hash)

ফলে args, jscpd version বা guard কোড বদলালেই key বদলায় — stale ফল কখনো পড়া হয় না। pinned npx spec
ছাড়া (অজানা local jscpd version) cache একদমই নয়। ভাঙা/অমিল/অপঠনযোগ্য entry = miss (gate নিজেই scan
করে) — cache কখনো gate-কে ব্যর্থ বা নরম করে না। লেখা atomic (tmp + os.replace)।
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess  # nosec B404 - static list-argv git invocation only
import tempfile
from pathlib import Path
from typing import Any, Iterable, Sequence

CACHE_SCHEMA = 1
CLONE_FIELDS = ("kind", "format", "lines", "tokens", "file_a", "start_a", "end_a", "file_b", "start_b", "end_b")
_ENGINE_FILES = ("detect_new_duplicates.py", "jscpd_baseline_cache.py")


def engine_fingerprint(ci_dir: Path = Path(__file__).resolve().parent) -> str:
    """বাংলা: guard-এর নিজের কোড বদলালে (scan/filter নিয়ম) পুরনো baseline অচল।"""
    digest = hashlib.sha256()
    for name in _ENGINE_FILES:
        digest.update(name.encode())
        digest.update((ci_dir / name).read_bytes())
    return digest.hexdigest()


def resolve_commit(base_ref: str, root: Path) -> str | None:
    res = subprocess.run(  # nosec B603 B607 - static list-argv git invocation, shell=False
        ["git", "rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}"],
        cwd=root, capture_output=True, text=True, check=False,
    )
    sha = res.stdout.strip()
    return sha if res.returncode == 0 and len(sha) == 40 else None


def cache_key(
    *, base_sha: str, kind: str, args: argparse.Namespace, jscpd: Sequence[str], pinned_spec: str, engine: str,
) -> str | None:
    """বাংলা: pinned jscpd spec argv-তে না থাকলে None — version অজানা, তাই cache নয়।"""
    if pinned_spec not in jscpd:
        return None
    material = {
        "schema": CACHE_SCHEMA, "base_sha": base_sha, "kind": kind, "min_lines": args.min_lines,
        "min_tokens": args.min_tokens, "similarity": args.similarity, "ignore": args.ignore,
        "jscpd": pinned_spec, "engine": engine,
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()


def _entry_path(cache_dir: Path, kind: str, key: str) -> Path:
    return cache_dir / f"baseline-{kind}-{key[:32]}.json"


def _valid_clone(item: Any, kind: str) -> bool:
    return (isinstance(item, dict) and set(item) == set(CLONE_FIELDS) and item["kind"] == kind
            and all(isinstance(item[f], str) for f in ("kind", "format", "file_a", "file_b"))
            and all(type(item[f]) is int for f in CLONE_FIELDS[2:] if f not in ("file_a", "file_b")))


def load(cache_dir: Path, kind: str, key: str) -> list[dict[str, Any]] | None:
    """Return the cached raw baseline clones, or None on any miss/mismatch/corruption."""
    try:
        payload = json.loads(_entry_path(cache_dir, kind, key).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("schema") != CACHE_SCHEMA or payload.get("key") != key:
        return None
    clones = payload.get("clones")
    if not isinstance(clones, list) or not all(_valid_clone(item, kind) for item in clones):
        return None
    return clones


def save(cache_dir: Path, kind: str, key: str, clones: Iterable[dict[str, Any]]) -> None:
    """Atomically persist a baseline; a failed write only costs a future rescan."""
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        payload = {"schema": CACHE_SCHEMA, "key": key, "kind": kind, "clones": list(clones)}
        fd, tmp = tempfile.mkstemp(prefix=".baseline-", dir=cache_dir)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream)
        os.replace(tmp, _entry_path(cache_dir, kind, key))
    except OSError as exc:
        print(f"[duplicate-regression] baseline cache write skipped: {exc}")
