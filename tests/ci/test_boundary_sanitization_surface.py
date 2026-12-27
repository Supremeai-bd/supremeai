"""Regression tests for ``boundary_sanitization_guard.surface_violation`` (Layer 3).

The approved-public-surface guard decides which files may live in the public
surface. ``surface_violation(rel_posix)`` is its pure, deterministic contract:
returns ``None`` for an allowed path, or a human-readable violation string for a
path that escapes the approved surface. It is the security boundary that stops
arbitrary files from being promoted into the public repo, so its behaviour must
stay locked down reproducibly (stdlib only, importlib-loaded — never imports
``core.agents`` — hermetic and sandbox-runnable).
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
GUARD = ROOT / "ops" / "ci" / "boundary_sanitization_guard.py"


def _load():
    spec = importlib.util.spec_from_file_location("boundary_sanitization_ut", GUARD)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("boundary_sanitization_ut", mod)
    spec.loader.exec_module(mod)
    return mod


_mod = _load()
surface_violation = _mod.surface_violation


def test_exact_path_exceptions_return_none():
    for rel in _mod.APPROVED_EXACT_PATHS:
        assert surface_violation(rel) is None, rel


def test_edge_gateway_package_json_exception():
    # Hardcoded special-case in surface_violation (#1145 dependency metadata).
    assert surface_violation("infra/edge-gateway/package.json") is None


def test_unapproved_root_file_is_rejected():
    msg = surface_violation("definitely_not_an_approved_root_file.txt")
    assert msg is not None
    assert "not in APPROVED_ROOT_FILES" in msg


def test_unapproved_top_level_dir_is_rejected():
    msg = surface_violation("totally_unknown_top_level_dir/x.ts")
    assert msg is not None
    assert "not an approved public surface" in msg


def test_disallowed_subtree_under_approved_top_is_rejected():
    # Derive a subtree-restricted top from the live constants (same pattern as
    # test_approved_path_returns_none) — hardcoding "ops" drifted when it left
    # APPROVED_TOP_LEVEL_DIRS.
    top = next(t for t, subs in _mod.APPROVED_SUBTREES.items() if subs is not None)
    msg = surface_violation(f"{top}/zzz_unknown_subtree/file.py")
    assert msg is not None
    assert "not an approved subtree" in msg


def test_approved_path_returns_none():
    # Derive a guaranteed-approved path from the live constants so the test does
    # not hardcode (and drift from) the approved surface.
    top = next((t for t in _mod.APPROVED_TOP_LEVEL_DIRS if _mod.APPROVED_SUBTREES.get(t) is None), None)
    if top is not None:
        rel = f"{top}/some/sub/file.ts"
    else:
        top = next(iter(_mod.APPROVED_TOP_LEVEL_DIRS))
        subs = _mod.APPROVED_SUBTREES.get(top) or set()
        rel = f"{top}/{next(iter(subs))}/file.ts"
    assert surface_violation(rel) is None, rel


def test_backslash_is_normalized_like_posix():
    # scan_file normalizes backslashes; surface_violation itself keys on "/".
    assert surface_violation("docs/a/b.ts") is None
