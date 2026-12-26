"""Unit tests for CI helper scripts: active_slot_status, prune_actions_caches, strip_damage_guard."""

from __future__ import annotations

from ops.ci import active_slot_status, prune_actions_caches, strip_damage_guard


def test_active_slot_status_dry_run_renders_table():
    md = active_slot_status.build_summary_markdown(dry_run=True)
    assert "Active Backend Slot Status" in md
    assert "Tiny AI Brain" in md


def test_prune_actions_caches_imports_and_exposes_main():
    assert callable(prune_actions_caches.main)


def test_strip_damage_guard_imports_and_exposes_main():
    assert callable(strip_damage_guard.main)
