#!/usr/bin/env python3
"""AUTO-ADAPTIVE SCRIPT LIB (v1): dynamic-behaviour helpers for scripts/.

বাংলা মন্তব্য (user problem): অনেক স্ক্রিপ্টে হার্ডকোড তালিকা (ফাইল ইনভেন্টরি,
satellite roster, টেবিলের নাম, baseline allowlist) থাকে — কোডবেস বদলালে সেগুলো
নিঃশব্দে পচে যায় (silent rot) এবং প্রতিবার হাতে আপডেট করতে হয়। scripts/lib/
auto_discovery.py যা "খুঁজে বের করে" (discovery), এই লিব তার ওপরে বসে
"স্বয়ংক্রিয় অভিযোজন" (adaptation) দেয় — তালিকা ম্যানুয়েলি রাখার বদলে
git-history, live DB, env বা registry SSOT থেকে derive করে।

DESIGN RULES (auto_discovery.py-এর চুক্তির ধারাবাহিকতা):
    1. stdlib only — যেকোনো স্ক্রিপ্ট, CI job বা cron এটি import করতে পারে।
    2. প্রতিটি helper env override মেনে চলে — operator কোড না ছেঁড়েই ভ্যালু pin করতে পারে।
    3. fail-loud ডিফল্ট (require() চুক্তি): খালি ফলাফল নিঃশব্দে green হতে দেওয়া হয় না।
    4. সব কমান্ড static list-argv subprocess (shell=False), timeout সহ।

USAGE (যেকোনো scripts/ ফাইল থেকে):

    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # scripts/
    from lib.auto_adaptive import (
        grandfathered_by_history, env_bool, env_list, load_json_registry,
        atomic_write_json, reference_count, pg_vector_columns, script_inventory,
    )
"""

from __future__ import annotations

import json
import os
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

# বাংলা মন্তব্য: সরাসরি চালালে (self-test) scripts/ path-এ নেই — bootstrap; package import-এ নীরব।
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # scripts/

from lib.auto_discovery import DiscoveryError, get_layout, require

__all__ = [
    "AdaptiveError",
    "DiscoveryError",  # re-export
    "atomic_write_json",
    "env_bool",
    "env_int",
    "env_list",
    "env_str",
    "git_first_add_epoch",
    "grandfathered_by_history",
    "load_json_registry",
    "pg_vector_columns",
    "reference_count",
    "require",  # re-export
    "script_inventory",
]


class AdaptiveError(RuntimeError):
    """বাংলা: adaptation-এর উৎস (git/db/registry) অজানা হলে fail-loud error।"""


# --------------------------------------------------------------------------- #
# Git-history baseline — হাতে-লেখা allowlist-এর স্বয়ংক্রিয় বিকল্প
# --------------------------------------------------------------------------- #

def git_first_add_epoch(rel_path: str, repo_root: Optional[Path] = None) -> Optional[float]:
    """একটি tracked পাথ প্রথম কবে git-এ added হয়েছিল (unix epoch, float)।

    বাংলা মন্তব্য: `git log --diff-filter=A` — rename/copy ধরার জন্য --follow নয়
    (per-path single call, cheap)। ফাইল git-এ না থাকলে (নতুন/untracked) বা
    shallow clone-এ history না পেলে None — caller নিজের fallback policy চালাবে।
    """
    root = (repo_root or get_layout().root).resolve()
    try:
        res = subprocess.run(  # nosec B603 B607 - static list-argv git invocation, no user input
            ["git", "log", "--diff-filter=A", "--format=%ct", "-1", "--", rel_path],
            cwd=str(root), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    out = res.stdout.strip()
    if not out:
        return None
    try:
        return float(out.splitlines()[-1])
    except ValueError:
        return None


def grandfathered_by_history(
    rel_paths: Iterable[str],
    anchor_rel_path: str,
    repo_root: Optional[Path] = None,
    fallback: Optional[Set[str]] = None,
) -> Tuple[Set[str], List[str]]:
    """anchor স্ক্রিপ্টের চেয়ে পুরনো পাথগুলো grandfathered হিসেবে বের করা।

    বাংলা মন্তব্য: এটাই হার্ডকোড baseline-এর রুট-সমাধান — "legacy" মানে
    যেসব ফাইল guard-টির জন্মের আগে থেকে ছিল; guard-এর পরে যোগ হওয়া প্রতিটি
    ফাইল নতুন স্প্রল, তালিকা ম্যানুয়েলি আপডেটের প্রয়োজন নেই কখনোই।

    Returns (grandfathered_set, warnings):
      - git history পাওয়া গেলে: creation-date < anchor-date → grandfathered।
      - history অজানা (shallow clone / git ব্যর্থ) হলে `fallback` সেট ব্যবহার
        হয় এবং একটি সৎ ::warning:: জারি হয় — নিঃশব্দ fail-open নিষিদ্ধ।
    """
    root = (repo_root or get_layout().root).resolve()
    anchor_epoch = git_first_add_epoch(anchor_rel_path, root)
    if anchor_epoch is None:
        anchor_epoch = time.time()  # বাংলা: anchor-ই অজানা → সবচেয়ে strict; fallback-ই ভরসা

    grandfathered: Set[str] = set()
    warnings: List[str] = []
    for rel in rel_paths:
        epoch = git_first_add_epoch(rel, root)
        if epoch is None:
            warnings.append(
                f"[adaptive] git history unavailable for {rel} "
                "(untracked বা shallow clone) — fallback allowlist ব্যবহার হচ্ছে"
            )
            if fallback is not None and Path(rel).name in {Path(f).name for f in fallback}:
                grandfathered.add(rel)
            continue
        if epoch <= anchor_epoch:
            # বাংলা: <= ব্যবহার — anchor-এর সাথে একই কমিটে জন্ম নেওয়া ফাইলও legacy
            # (একই সেকেন্ডের commit-epoch সমান হয়; এগুলো guard-এর সমবয়সী বৈধ ফাইল)।
            grandfathered.add(rel)
    return grandfathered, warnings


# --------------------------------------------------------------------------- #
# Dynamic env config — typed, override-friendly
# --------------------------------------------------------------------------- #

def env_str(name: str, default: str = "") -> str:
    val = os.getenv(name)
    return default if val is None or val.strip() == "" else val.strip()


def env_bool(name: str, default: bool = False) -> bool:
    """বাংলা: 1/true/yes/on → True; 0/false/no/off → False; অন্য কিছু → default।"""
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    val = raw.strip().lower()
    if val in {"1", "true", "yes", "on"}:
        return True
    if val in {"0", "false", "no", "off"}:
        return False
    return default


def env_int(name: str, default: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def env_list(name: str, default: Optional[List[str]] = None) -> List[str]:
    """কমা-বিভক্ত env তালিকা; খালি/অনুপস্থিত হলে default।"""
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return list(default or [])
    return [part.strip() for part in raw.split(",") if part.strip()]


# --------------------------------------------------------------------------- #
# Registry SSOT loading — JSON, fail-loud, env-pin
# --------------------------------------------------------------------------- #

def load_json_registry(
    rel_path: str,
    repo_root: Optional[Path] = None,
    required: bool = True,
    env: str = "",
) -> Optional[dict]:
    """রিপোর ভেতরের JSON registry SSOT লোড (একই ফাইল বারবার parse-এর শেষ)।

    env override: env নামের ভ্যারিয়েবলে absolute/relative পাথ দিলে সেটিই পড়ে
    (operator CI-তে ভিন্ন registry pin করতে পারে)। required=True এবং ফাইল না
    পাওয়া গেলে DiscoveryError — নিঃশব্দে {} ফেরানো নিষিদ্ধ (fail-loud চুক্তি)।
    """
    root = (repo_root or get_layout().root).resolve()
    override = os.getenv(env) if env else None
    path = Path(override).resolve() if override else (root / rel_path)
    if not path.is_file():
        if required:
            raise DiscoveryError(
                f"registry SSOT missing: {path} "
                f"(env override: {env or '—'}) — hardcode ফিরিয়ে আনার বদলে registry ঠিক করো"
            )
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise DiscoveryError(f"registry unreadable {path}: {exc}") from exc


# --------------------------------------------------------------------------- #
# Crash-safe report writing
# --------------------------------------------------------------------------- #

def atomic_write_json(path: Path | str, data: object, sort_keys: bool = False) -> Path:
    """tmp ফাইলে লিখে os.replace — অর্ধেক-লেখা (torn) JSON রিপোর্ট অসম্ভব।

    বাংলা মন্তব্য: CI report পড়া guard প্রায়ই লেখার মাঝপথে চলে আসে;
    torn file-কে valid ধরে নেওয়া false-green-এর একটি জনপ্রিয় উৎস।
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, sort_keys=sort_keys, ensure_ascii=False)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    finally:
        # বাংলা: replace সফল হলে tmp আর থাকে না; ব্যর্থ হলে রেশ পরিষ্কার।
        if os.path.exists(tmp_name):
            try:
                os.remove(tmp_name)
            except OSError:
                pass
    return target


# --------------------------------------------------------------------------- #
# Reference counting — ডিলিট/কনসোলিডেশন সিদ্ধান্তের প্রমাণ
# --------------------------------------------------------------------------- #

def reference_count(rel_path: str, repo_root: Optional[Path] = None) -> int:
    """একটি পাথের নাম রিপোর আর কোথায় কোথায় উল্লিখিত (git grep, tracked মাত্র)।

    বাংলা মন্তব্য: "dead script" প্রমাণের স্ট্যান্ডার্ড যন্ত্র — নিজের ফাইল,
    generated index (scripts/ops/_INDEX.md) ও generated docs বাদ দিয়ে গণনা;
    0 = কোনো wiring নেই। ডিলিটের আগে এটি চালানো বাধ্যতামূলক (verify-first)।
    """
    root = (repo_root or get_layout().root).resolve()
    needle = Path(rel_path).name
    try:
        res = subprocess.run(  # nosec B603 B607 - static list-argv git invocation, no user input
            ["git", "grep", "-I", "-c", "-F", needle, "--", "."],
            cwd=str(root), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return -1  # বাংলা: git ব্যর্থ = অজানা; 0 নয় (অজানাকে dead দাবি করা যাবে না)
    if res.returncode not in (0, 1):
        return -1
    generated = {"scripts/ops/_INDEX.md"}
    count = 0
    for line in (res.stdout or "").splitlines():
        file_part, _, _hits = line.partition(":")
        if file_part == rel_path or file_part.replace("\\", "/") in generated:
            continue
        if file_part.startswith("docs/generated/"):
            continue
        count += 1
    return count


# --------------------------------------------------------------------------- #
# Live-DB inventory — pgvector টেবিল তালিকা হার্ডকোডের বিকল্প
# --------------------------------------------------------------------------- #

def pg_vector_columns(cursor: object) -> List[Dict[str, str]]:
    """DB-র সব vector-ধারী কলাম live আবিষ্কার (নতুন টেবিল অটো-কভার)।

    বাংলা মন্তব্য: hardcoded ["ai_memory", "knowledge_base", ...] তালিকা
    নতুন embedding টেবিল যোগ হলে পিছিয়ে পড়ে; information_schema থেকে
    udt_name IN ('vector','halfvec','sparsevec') জিজ্ঞেস করলে তালিকা কখনোই
    পুরনো হয় না। একই cursor-ভিত্তিক চুক্তি → fake cursor দিয়ে টেস্টেবল।
    """
    cursor.execute(
        """
        SELECT table_name, column_name, udt_name
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND udt_name IN ('vector', 'halfvec', 'sparsevec')
        ORDER BY table_name, column_name;
        """
    )
    rows = cursor.fetchall() or []
    return [
        {"table": str(r[0]), "column": str(r[1]), "type": str(r[2])}
        for r in rows
    ]


# --------------------------------------------------------------------------- #
# Script inventory — scripts/ গাছের জীবন্ত তালিকা
# --------------------------------------------------------------------------- #

def script_inventory(subdir: str = "scripts", tracked_only: bool = True) -> List[Path]:
    """git-tracked python স্ক্রিপ্টের জীবন্ত তালিকা (auto_discovery-র ওপর পাতলা স্তর)।

    বাংলা মন্তব্য: যেকোনো guard/index-এর ইনপুট হিসেবে ব্যবহারযোগ্য —
    tracked_only=True দিলে untracked stray ইনভেন্টরিতে ঢুকে phantom-row
    তৈরি করতে পারে না (auto_discovery চুক্তি)।
    """
    from lib.auto_discovery import discover_py_files

    layout = get_layout()
    base = layout.root / subdir
    if not base.is_dir():
        raise DiscoveryError(f"script inventory base missing: {base}")
    return discover_py_files(base=base, env="", tracked_only=tracked_only)


if __name__ == "__main__":  # self-test:  python scripts/lib/auto_adaptive.py
    lay = get_layout()
    print(f"repo        : {lay.root}")
    print(f"scripts     : {len(script_inventory())} tracked .py")
    g, warns = grandfathered_by_history(
        ["scripts/lib/auto_adaptive.py", "scripts/lib/auto_discovery.py"],
        anchor_rel_path="scripts/ci/sprawl_guard.py",
    )
    print(f"grandfathered: {sorted(g)}")
    for w in warns:
        print(w)
    print(f"refs(sprawl_guard) : {reference_count('scripts/ci/sprawl_guard.py')}")
    print(f"env sample         : SUPREMEAI_REPO_ROOT={env_str('SUPREMEAI_REPO_ROOT') or '—'}")
