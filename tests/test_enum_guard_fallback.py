"""Regression tests for ``EnumGuard.safe_fallback`` (issue #2373 — failure/fallback semantics).

#2373 acceptance calls for "failure/fallback semantics" per selected capability. The
``EnumGuard.safe_fallback`` helper is the project's canonical graceful-degradation
primitive: a *valid* value is parsed and returned, while an *invalid* value must
degrade to the supplied fallback member instead of raising or silently dropping.
This suite locks that contract down reproducibly (no model, no network, stdlib only).

Loads ``core.enum_guard`` via importlib ONLY — it never imports ``core.agents`` — so
the suite stays hermetic and sandbox-runnable.
"""

from __future__ import annotations

import enum
import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
MOD = ROOT / "apps" / "core" / "enum_guard.py"


def _load():
    spec = importlib.util.spec_from_file_location("enum_guard_under_test", MOD)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("enum_guard_under_test", mod)
    spec.loader.exec_module(mod)
    return mod


_mod = _load()
EnumGuard = _mod.EnumGuard


class Surface(enum.Enum):
    """A stand-in capability surface used only by this test."""

    WEB = "web"
    MOBILE = "mobile"
    DESKTOP = "desktop"
    CLI = "cli"


FALLBACK = Surface.WEB


def test_valid_member_returns_member_not_fallback():
    assert EnumGuard.safe_fallback(Surface, Surface.MOBILE, FALLBACK) is Surface.MOBILE


def test_valid_name_string_is_case_insensitive():
    assert EnumGuard.safe_fallback(Surface, "mobile", FALLBACK) is Surface.MOBILE
    assert EnumGuard.safe_fallback(Surface, "DESKTOP", FALLBACK) is Surface.DESKTOP


def test_valid_value_string_resolves_by_value():
    assert EnumGuard.safe_fallback(Surface, "cli", FALLBACK) is Surface.CLI


def test_invalid_value_returns_fallback_without_raising():
    # The contract: invalid input degrades to the fallback; it must NOT raise.
    assert EnumGuard.safe_fallback(Surface, "nintendo", FALLBACK) is FALLBACK
    assert EnumGuard.safe_fallback(Surface, 123, FALLBACK) is FALLBACK
    assert EnumGuard.safe_fallback(Surface, None, FALLBACK) is FALLBACK


def test_fallback_is_always_a_member_of_the_enum():
    # Defensive contract: whatever comes back must be a usable enum member.
    for bad in ("", "xyz", 0, object()):
        result = EnumGuard.safe_fallback(Surface, bad, FALLBACK)
        assert isinstance(result, Surface)
        assert result is FALLBACK


def test_fallback_is_reproducible_for_same_invalid_input():
    # Reproducible regression: identical invalid input yields identical fallback.
    first = EnumGuard.safe_fallback(Surface, "purple", FALLBACK)
    second = EnumGuard.safe_fallback(Surface, "purple", FALLBACK)
    assert first is second is FALLBACK
