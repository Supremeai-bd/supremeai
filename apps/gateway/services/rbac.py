"""gateway/services/rbac.py — minimal RBAC role/permission model (Phase D.1).

ROLE SSOT (Issue #1102, divergent-enum sweep)
    This module used to declare its own `Role` with three members
    (ADMIN / OPERATOR / VIEWER) while `core/security/authentication/rbac.py`
    declared four (OWNER / ADMIN / OPERATOR / VIEWER). The same name, two
    different vocabularies — and the divergence was fail-closed in the worst
    way: an OWNER token reaching this module raised `ValueError` inside
    `Role("owner")`, so `has_permission` returned False and the highest role in
    the system was silently denied everything the gateway gates.

    `Role` is now re-exported from the canonical module, so the two can never
    disagree again and `OWNER` resolves.

WHAT IS DELIBERATELY NOT CHANGED
    The gateway keeps its OWN permission vocabulary. core's catalogue
    (admin / audit / manage_billing / deploy / manage_api_keys) and this one
    (delete / manage_users / manage_keys / approve_hitl) are different models
    for different surfaces, not two spellings of one model. Unifying them
    would be a behaviour change dressed up as a cleanup, so it is left alone.

    `OWNER` is added to this module's own catalogue with the superset of what
    ADMIN already grants here. An owner outranks an admin; it does not need a
    new vocabulary to say so.

    `has_permission` and `role_for` keep their exact fail-closed behaviour:
    an unrecognised role is False / None, never an allow.

NOTE
    `docs/generated/architecture_gap_map.json` lists `gateway.services.rbac` as
    unreachable from the deployment entrypoints, so nothing regresses here —
    this is a hazard removed from a dormant module, not a live path changed.
"""

from __future__ import annotations

from typing import FrozenSet

# ── Canonical Role (single source of truth) ─────────────────────────────────
# Re-exported, not redefined. `OWNER` now resolves here exactly as it does in
# core, which is the whole point of the sweep.
from core.security import Role  # বাংলা (D5 2026-12-30): পাবলিক facade — গভীর private import এখন Contract-5-এ নিষিদ্ধ

__all__ = ["Role", "PERMISSIONS", "has_permission", "role_for"]


# Permission catalogue — this module's own vocabulary, unchanged.
PERMISSIONS: dict[Role, FrozenSet[str]] = {
    # Added by the divergent-enum sweep: OWNER is the highest role in the
    # canonical hierarchy and must not be silently denied. Superset of ADMIN.
    Role.OWNER: frozenset(
        {"read", "write", "delete", "manage_users", "manage_keys", "approve_hitl"}
    ),
    Role.ADMIN: frozenset(
        {"read", "write", "delete", "manage_users", "manage_keys", "approve_hitl"}
    ),
    Role.OPERATOR: frozenset({"read", "write", "approve_hitl"}),
    Role.VIEWER: frozenset({"read"}),
}


def has_permission(role: str | Role, permission: str) -> bool:
    """Fail-closed permission check.

    An unrecognised role, or a role absent from the catalogue, is denied —
    never allowed. Unchanged from before the sweep apart from `Role` now being
    the canonical enum, which is what makes `OWNER` resolvable.
    """
    try:
        r = role if isinstance(role, Role) else Role(role)
    except ValueError:
        return False
    return permission in PERMISSIONS.get(r, frozenset())


def role_for(value: str) -> Role | None:
    """Resolve a role string, or None. Fail-closed — never guesses."""
    try:
        return Role(value)
    except ValueError:
        return None
