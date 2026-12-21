"""Unit tests for 9-Folder Canonical Root Allowlist Guard (#2567)."""

from __future__ import annotations

from pathlib import Path

from ops.ci.root_layout_guard import (
    CANONICAL_ROOT_DIRS,
    LEGACY_ROOT_DIRS,
    find_disallowed_root_dirs,
)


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


def test_frozen_legacy_roots_are_exempt_but_new_sprawl_still_fails(monkeypatch):
    """#2567-এর পরও infrastructure/ + vscode/ ইচ্ছাকৃতভাবে tracked থেকে যায়
    (twin-policy SSOT + legacy npm lock #2059) — ওরা allowlist-এর
    বাইরে, কিন্তু নতুন যেকোনো root dir এখনো fail-close হবে।
    A5 (#2371) দুটো root খালি করেছে (LEGACY_ROOT_DIRS = ∅) — র্যাচেট
    মেকানিজম অক্ষত, shrink-to-empty সম্পন্ন।"""
    monkeypatch.setattr(
        "ops.ci.root_layout_guard.tracked_top_level_dirs",
        lambda _root: set(CANONICAL_ROOT_DIRS) | set(LEGACY_ROOT_DIRS),
    )
    assert find_disallowed_root_dirs(Path(".")) == []
    monkeypatch.setattr(
        "ops.ci.root_layout_guard.tracked_top_level_dirs",
        lambda _root: set(CANONICAL_ROOT_DIRS) | set(LEGACY_ROOT_DIRS) | {"brand_new"},
    )
    assert find_disallowed_root_dirs(Path(".")) == ["brand_new"]
