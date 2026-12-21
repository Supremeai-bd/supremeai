# বাংলা মন্তব্য (#2292/#2374 seat-entitlement truth, design §12.2): plans_ssot-এর
# canonical ``max_seats`` ও edge ``userTeam.ts`` catalog-এর parity। unknown/missing
# plan → Free safe-fail (1 seat), Pro fallback নিষিদ্ধ; DB override শুধু valid
# non-negative int নিতে পারে (নাহলে code limit-এ fail-closed)।

from __future__ import annotations

import re
from pathlib import Path

from core.services import plans_ssot

REPO_ROOT = Path(__file__).resolve().parents[4]
EDGE_USER_TEAM = REPO_ROOT / "infra" / "edge-gateway" / "src" / "lib" / "userTeam.ts"  # #2567: infrastructure/ → infra/

EXPECTED_SEATS = {"free": 1, "starter": 1, "pro": 10, "enterprise": 50}


def test_code_tier_limits_carry_canonical_max_seats() -> None:
    assert {p: c["max_seats"] for p, c in plans_ssot.CODE_TIER_LIMITS.items()} == EXPECTED_SEATS


def test_limit_fields_include_max_seats_for_validated_overrides() -> None:
    assert "max_seats" in plans_ssot.LIMIT_FIELDS


def test_all_plans_expose_integer_max_seats() -> None:
    for plan, cfg in plans_ssot.all_plans().items():
        value = cfg.get("max_seats")
        assert isinstance(value, int) and not isinstance(value, bool), plan
        assert value >= 1, plan


def test_max_seats_for_known_plans() -> None:
    assert plans_ssot.max_seats_for("pro") == 10
    assert plans_ssot.max_seats_for("PRO") == 10
    assert plans_ssot.max_seats_for("free") == 1
    assert plans_ssot.max_seats_for("starter") == 1
    assert plans_ssot.max_seats_for("enterprise") == 50


def test_max_seats_for_safe_fail_without_pro_fallback() -> None:
    for unknown in (None, "", "   ", "trial", "guest", 123, True):
        assert plans_ssot.max_seats_for(unknown) == 1  # type: ignore[arg-type]


def test_db_override_max_seats_validated_fail_closed(monkeypatch) -> None:
    import core.database.control_plane_client as cp

    catalog = {
        "pro": {"max_seats": "lots"},  # invalid type → rejected
        "free": {"max_seats": -3},  # negative → rejected
        "enterprise": {"max_seats": 60},  # valid → applied
    }
    monkeypatch.setattr(
        cp,
        "get_control_plane_config",
        lambda key, default=None: catalog if key == "plans.catalog" else default,
    )
    limits = plans_ssot.tier_limits()
    assert limits["pro"]["max_seats"] == 10  # code limit fail-closed
    assert limits["free"]["max_seats"] == 1  # code limit fail-closed
    assert limits["enterprise"]["max_seats"] == 60  # valid override applied
    assert plans_ssot.max_seats_for("enterprise") == 60
    assert plans_ssot.max_seats_for("pro") == 10


def test_edge_catalog_parity_with_core() -> None:
    """edge ``PLAN_SEAT_CATALOG`` এবং core ``CODE_TIER_LIMITS`` একই মান দিতে হবে।"""
    text = EDGE_USER_TEAM.read_text(encoding="utf-8")
    match = re.search(
        r"export const PLAN_SEAT_CATALOG: Record<string, number> = \{([^}]*)\}",
        text,
    )
    assert match, "PLAN_SEAT_CATALOG not found in edge userTeam.ts"
    edge = {
        key.strip(): int(value)
        for key, value in re.findall(r"(\w+)\s*:\s*(\d+)", match.group(1))
    }
    assert edge == EXPECTED_SEATS
    assert edge == {p: c["max_seats"] for p, c in plans_ssot.CODE_TIER_LIMITS.items()}
