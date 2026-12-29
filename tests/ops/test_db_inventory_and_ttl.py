"""Roadmap DB1/DB4 (2026-12-29): migration inventory + Redis TTL ratchet tests.

চুক্তি:
  * migration inventory SSOT parser reuse (check_single_alembic_head.py) —
    বাস্তব chain এক head, artifact fresh, integrity error নীরব পাস নয়;
  * TTL guard detector: TTL-হীন cache-write ধরে, positional setex-স্টাইল
    বৈধ গণ্য করে, টেস্ট ফাইল বাদ দেয়; ratchet growth/stale fail করে।
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _load(name: str, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, REPO / name)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(module_name, module)
    spec.loader.exec_module(module)
    return module


migration_inv = _load("ops/db/generate_migration_inventory.py", "audit_migration_inventory")
redis_ttl = _load("ops/db/redis_ttl_policy_guard.py", "audit_redis_ttl_guard")


def test_real_chain_inventory_is_single_head_and_fresh():
    inventory = migration_inv.build(REPO)
    assert inventory["integrity_errors"] == [], inventory["integrity_errors"]
    assert len(inventory["heads"]) == 1, "roadmap DB1: exactly one alembic head"
    assert inventory["python_migration_count"] >= 30
    assert inventory["unreadable_files"] == []


def test_committed_inventory_artifact_matches_source():
    committed = json.loads((REPO / "docs/generated/migration_inventory.json").read_text(encoding="utf-8"))
    current = migration_inv.build(REPO)
    for key in ("python_migration_count", "sql_migration_count", "heads", "integrity_errors"):
        assert committed[key] == current[key], key
    assert committed["heads"] == current["heads"]


def test_ttl_detector_flags_missing_ttl_and_honors_positional(tmp_path):
    src = (
        "async def go(cache, r):\n"
        "    await cache.set('k', 'v')\n"
        "    await cache.set('k', 'v', ttl=30)\n"
        "    r.set('k', 'v', ex=60)\n"
        "    cache.hset('h', 'f', 'v')\n"
    )
    path = tmp_path / "svc.py"
    path.write_text(src, encoding="utf-8")
    lines = redis_ttl.scan_file(path)
    assert len(lines) == 2, lines


def test_ttl_detector_ignores_non_cache_receivers(tmp_path):
    path = tmp_path / "other.py"
    path.write_text("db.set('x', 1)\ncounter.set('x', 1)\n", encoding="utf-8")
    assert redis_ttl.scan_file(path) == []


def test_ttl_ratchet_growth_and_stale_detection():
    current = {"a.py": [1, 2], "b.py": [5]}
    frozen_ok = {"a.py": 2, "b.py": 1}
    assert redis_ttl.compare(current, frozen_ok) == []
    growth = {"a.py": 1, "b.py": 1}
    assert any("growth" in v for v in redis_ttl.compare(current, growth))
    stale = {"a.py": 2, "b.py": 1, "gone.py": 3}
    assert any("BASELINE STALE" in v for v in redis_ttl.compare(current, stale))


def test_self_test_modes_pass():
    assert migration_inv.self_test() == 0
    assert redis_ttl.self_test() == 0
