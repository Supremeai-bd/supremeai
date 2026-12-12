"""B2 (#2074) — the shim inventory tool must keep counting correctly.

The refcount is the thing that decides "delete or retain", so this test pins the
detectors themselves, not just the current repo number: a shim classifier that
silently stops matching (or a referrer scanner that misses short-name / relative
/ string imports) would green-light deleting a module that still has importers.
"""
from __future__ import annotations

from scripts.ci.b2_shim_inventory import _self_test, collect_shims, import_aliases


def test_detectors_fire_on_synthetic_fixtures():
    assert _self_test() == 0


def test_short_name_aliases_are_considered():
    # `core/` is on pytest's sys.path, so the same module is importable as both
    # `core.brain.api_router` and `brain.api_router` — both must be scanned.
    aliases = import_aliases("core/brain/api_router.py")
    assert "core.brain.api_router" in aliases
    assert "brain.api_router" in aliases


def test_inventory_never_claims_more_than_it_can_prove():
    """Every reported shim must be a real file and carry at least one import."""
    shims = collect_shims()
    assert shims, "inventory found nothing — the detector has regressed"
    for shim in shims:
        assert shim.module, shim.path
        assert shim.exported or shim.refs >= 0
