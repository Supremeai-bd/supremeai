"""Role SSOT regression battery — divergent-enum sweep (Issue #1102).

`gateway/services/rbac.py` declared its own `Role` with three members while
`core/security/authentication/rbac.py` declared four. The same name, two
vocabularies, and the divergence failed in the worst direction:

    Role("owner")  ->  ValueError  ->  has_permission returns False

so the HIGHEST role in the system was silently denied everything the gateway
gates. Fail-closed, yes — but a privilege model that cannot express its own top
role is a defect, not a safety property.

These tests pin both halves of the fix:
  1. `Role` is the canonical object, so the two modules cannot drift again
  2. the gateway keeps its OWN permission vocabulary and its fail-closed
     behaviour — nothing that worked before stops working
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATEWAY_RBAC = ROOT / "apps" / "gateway" / "services" / "rbac.py"
CORE_RBAC = ROOT / "apps" / "core" / "security" / "authentication" / "rbac.py"


def _source(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _enum_members(src: str, name: str) -> list[str]:
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return [s.targets[0].id for s in node.body
                    if isinstance(s, ast.Assign) and isinstance(s.targets[0], ast.Name)]
    return []


# ── 1. One Role, not two ────────────────────────────────────────────────────

@pytest.mark.tier1
def test_gateway_no_longer_declares_its_own_role():
    src = _source(GATEWAY_RBAC)
    assert "class Role" not in src, (
        "gateway/services/rbac.py declares its own Role again — the divergence "
        "that denied OWNER would return")


@pytest.mark.tier1
def test_gateway_reexports_the_canonical_role():
    # বাংলা মন্তব্য: D5 (Contract-5) deep private import নিষিদ্ধ করেছে — public facade-ই canonical entry।
    assert "from core.security import Role" in _source(GATEWAY_RBAC)


@pytest.mark.tier1
def test_core_is_the_four_role_vocabulary():
    members = _enum_members(_source(CORE_RBAC), "Role")
    assert members == ["OWNER", "ADMIN", "OPERATOR", "VIEWER"], members


@pytest.mark.tier1
def test_the_highest_role_is_representable():
    """The whole point: OWNER must resolve, not raise."""
    assert "OWNER" in _enum_members(_source(CORE_RBAC), "Role")


# ── 2. The gateway keeps its own permission vocabulary ──────────────────────

@pytest.mark.tier1
def test_owner_is_in_the_gateway_permission_catalogue():
    src = _source(GATEWAY_RBAC)
    assert "Role.OWNER" in src, "OWNER has no entry — it would be denied everything"


@pytest.mark.tier1
def test_owner_outranks_admin_in_the_gateway_catalogue():
    """An owner must not be able to do LESS than an admin."""
    tree = ast.parse(_source(GATEWAY_RBAC))
    perms: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        # `PERMISSIONS: dict[...] = {...}` is an AnnAssign, not a plain Assign.
        if isinstance(node, ast.AnnAssign):
            target = getattr(node.target, "id", "")
            value = node.value
        elif isinstance(node, ast.Assign):
            target = getattr(node.targets[0], "id", "")
            value = node.value
        else:
            continue
        if target != "PERMISSIONS" or value is None:
            continue
        for k, v in zip(value.keys, value.values):
            role = ast.unparse(k).split(".")[-1]
            # Values are written as `frozenset({...})`, so unwrap the call to
            # reach the set literal.
            if isinstance(v, ast.Call) and v.args:
                v = v.args[0]
            if isinstance(v, (ast.Set, ast.Tuple, ast.List)):
                perms[role] = {e.value for e in v.elts if isinstance(e, ast.Constant)}
    assert perms, "PERMISSIONS not found"
    assert perms["OWNER"] >= perms["ADMIN"], "OWNER does not cover ADMIN's permissions"
    assert perms["ADMIN"] >= perms["OPERATOR"] >= perms["VIEWER"]


@pytest.mark.tier1
def test_permission_catalogue_covers_every_canonical_role():
    """A role with no entry is denied everything — every role needs one."""
    src = _source(GATEWAY_RBAC)
    for role in ("OWNER", "ADMIN", "OPERATOR", "VIEWER"):
        assert f"Role.{role}" in src, f"{role} missing from the catalogue"


# ── 3. Fail-closed behaviour is unchanged ───────────────────────────────────

@pytest.mark.tier1
def test_has_permission_still_fails_closed():
    src = _source(GATEWAY_RBAC)
    assert "except ValueError:" in src
    assert "return False" in src, "an unknown role must be denied, never allowed"
    assert "PERMISSIONS.get(r, frozenset())" in src, (
        "a role absent from the catalogue must yield an empty set, not a default allow")


@pytest.mark.tier1
def test_role_for_still_returns_none_for_unknown():
    src = _source(GATEWAY_RBAC)
    assert "def role_for" in src and "except ValueError:" in src
    assert "return None" in src


@pytest.mark.tier1
def test_gateway_imports_nothing_heavier_than_it_already_needs():
    """The re-export pulls core.security, which pulls fastapi. The gateway IS a
    FastAPI service, so this is not a new runtime dependency — but pin it so a
    future move to a lean module is a deliberate act, not an accident."""
    src = _source(GATEWAY_RBAC)
    assert "from core.security import Role" in src  # facade (D5 Contract-5); deep path আর নয়
    # core.security/__init__ imports fastapi; the gateway ships it. Document, don't fail.
