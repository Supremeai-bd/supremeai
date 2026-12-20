"""Unit tests for 9-Folder Canonical Root Allowlist Guard (#2567)."""

from __future__ import annotations

from pathlib import Path

from ops.ci.root_layout_guard import CANONICAL_ROOT_DIRS, find_disallowed_root_dirs


def test_canonical_root_dirs_count_is_nine():
    assert len(CANONICAL_ROOT_DIRS) == 9
    assert "apps" in CANONICAL_ROOT_DIRS
    assert "public-mirror" in CANONICAL_ROOT_DIRS
    assert "skills" in CANONICAL_ROOT_DIRS


def test_disallowed_root_dir_detected(monkeypatch):
    monkeypatch.setattr(
        "ops.ci.root_layout_guard.tracked_top_level_dirs",
        lambda _root: set(CANONICAL_ROOT_DIRS) | {"random_sprawl"},
    )
    assert find_disallowed_root_dirs(Path(".")) == ["random_sprawl"]
