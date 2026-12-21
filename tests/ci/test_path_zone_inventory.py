"""Unit tests for path_zone_inventory — Phase 1 zone classifier + group-key ratchet (Refs #2371)."""

from __future__ import annotations

import json
from pathlib import Path

from ops.ci.path_zone_inventory import (
    classify,
    gap_key,
    guard,
    inventory,
    load_manifest,
)

MANIFEST = {
    "two_way": {"dirs": ["src", "packages"], "files": ["server.ts", "package.json"]},
    "public_only": [".github/**", "knowledge-share/**", "package-lock.json"],
    "private_only": ["apps/**", "ops/**", ".patches/**"],
    "ignore_both": ["**/node_modules/**", ".git/**"],
}


def test_two_way_dir_and_file():
    assert classify("src/app.ts", "public", MANIFEST) == {"zone": "two_way", "gap": "ok"}
    assert classify("server.ts", "public", MANIFEST) == {"zone": "two_way", "gap": "ok"}
    assert classify("packages/x/y.ts", "public", MANIFEST) == {"zone": "two_way", "gap": "ok"}


def test_unsynced_zone_is_ok_on_both_sides():
    """Phase 2 (#2371): `unsynced` = engine never syncs — no gap, no conflict."""
    m = {**MANIFEST, "unsynced": {"dirs": ["e2e", "src-tauri", "ops/ci", ".patches"], "files": ["AGENTS.md"]}}
    # B1 twin surface: both sides valid, never a gap/conflict
    assert classify("ops/ci/repo_sync_router.py", "public", m) == {"zone": "unsynced", "gap": "ok"}
    assert classify("ops/ci/tool.py", "private", m) == {"zone": "unsynced", "gap": "ok"}
    assert classify(".patches/private/p.patch", "public", m) == {"zone": "unsynced", "gap": "ok"}
    assert classify("e2e/x.test.ts", "public", m) == {"zone": "unsynced", "gap": "ok"}
    assert classify("src-tauri/main.rs", "private", m) == {"zone": "unsynced", "gap": "ok"}
    assert classify("AGENTS.md", "private", m) == {"zone": "unsynced", "gap": "ok"}
    # private raw two_way dir is OK (docs/-style dual content; root_layout_guard
    # keeps the impossible-raw dirs out)
    assert classify("src/app.ts", "private", m) == {"zone": "two_way", "gap": "ok"}


def test_ignore_both_wins():
    assert classify("node_modules/a/b.js", "public", MANIFEST)["zone"] == "ignore_both"
    assert classify(".git/config", "private", MANIFEST)["zone"] == "ignore_both"


def test_public_only_and_private_only_sides():
    assert classify(".github/workflows/ci.yml", "public", MANIFEST) == {"zone": "public_only", "gap": "ok"}
    assert classify("apps/core/main.py", "private", MANIFEST) == {"zone": "private_only", "gap": "ok"}
    # side conflicts: private_only path on public side, public_only raw path on private side
    assert classify("ops/ci/tool.py", "public", MANIFEST) == {"zone": "private_only", "gap": "side_conflict"}
    assert classify(".github/workflows/ci.yml", "private", MANIFEST) == {"zone": "public_only", "gap": "side_conflict"}


def test_private_mirror_strip_to_two_way():
    # public-mirror-এর ভেতরের two_way path = বৈধ mirror copy
    assert classify("public-mirror/src/app.ts", "private", MANIFEST) == {"zone": "two_way", "gap": "ok"}
    # mirror-এর public_only copy (pull-ফল) = বৈধ
    assert classify("public-mirror/.github/workflows/x.yml", "private", MANIFEST) == {
        "zone": "public_only",
        "gap": "ok",
    }
    # mirror-এর undeclared core = unclassified gap
    assert classify("public-mirror/docs/a.md", "private", MANIFEST) == {
        "zone": "unclassified",
        "gap": "unclassified",
    }


def test_unclassified_and_gap_keys():
    assert classify("tests/test_x.py", "private", MANIFEST) == {"zone": "unclassified", "gap": "unclassified"}
    assert gap_key("tests/test_x.py") == "tests"
    assert gap_key("README.md") == "<root>/README.md"
    assert gap_key("public-mirror/docs/a.md") == "public-mirror/docs"
    assert gap_key("public-mirror/README.md") == "public-mirror"


def test_inventory_counts_and_keys():
    paths = [
        "src/a.ts",              # two_way
        ".github/w.yml",         # public_only (public side)
        "tests/t.py",            # gap
        "README.md",             # gap (root)
    ]
    rep = inventory(paths, "public", MANIFEST)
    assert rep["total"] == 4
    assert rep["zones"]["two_way"] == 1
    assert rep["gaps"]["gap_keys"] == ["<root>/README.md", "tests"]


def test_guard_ratchet_new_group_fails():
    rep = inventory(["tests/t.py"], "private", MANIFEST)
    baseline = {"private": ["tests"], "public": []}
    code, _msg = guard(rep, baseline)
    assert code == 0
    # নতুন gap group → fail
    rep2 = inventory(["tests/t.py", "brand_new/x.py"], "private", MANIFEST)
    code2, msg2 = guard(rep2, baseline)
    assert code2 == 1
    assert "brand_new" in msg2


def test_guard_ratchet_requires_shrink():
    rep = inventory(["tests/t.py"], "private", MANIFEST)
    # baseline-এ এমন key যা আর gap নয় → shrink বাধ্যতামূলক
    baseline = {"private": ["tests", "already_fixed"], "public": []}
    code, msg = guard(rep, baseline)
    assert code == 1
    assert "already_fixed" in msg


def test_guard_missing_baseline_fails_closed():
    rep = inventory([], "private", MANIFEST)
    code, msg = guard(rep, None)
    assert code == 1
    assert "baseline missing" in msg


def test_repo_manifest_loads_and_has_zones(tmp_path: Path):
    # live SSOT: চারটি zone key থাকতেই হবে
    manifest = load_manifest(Path("ops/ci/repo_sync_manifest.yml"))
    for key in ("two_way", "public_only", "private_only", "ignore_both"):
        assert key in manifest, key


def test_dated_baseline_is_valid_and_shrink_only():
    raw = json.loads(Path("config/ci/path_zone_gaps.baseline.json").read_text(encoding="utf-8"))
    assert raw["schema"] == "path-zone-gaps/1"
    assert raw["dated"] == "2026-12-21"
    assert isinstance(raw["private"], list) and isinstance(raw["public"], list)
    assert raw["private"] == sorted(raw["private"])
    assert "Shrink-only" in raw["note"] or "shrink" in raw["note"]
