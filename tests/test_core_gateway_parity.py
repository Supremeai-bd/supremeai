"""
tests/test_core_gateway_parity.py — Unit test for Core-Gateway Parity Guard (#761).

History (2026-12-20): the guard compares byte-parity across
`COMMON_DOMAINS` (core/services ↔ gateway/services, middleware). Those  # বাংলা মন্তব্য (#2631): ws জোড়া সরানো হয়েছে
mirror surfaces dissolved — gateway now imports `core.*` directly or keeps
independent implementations (F6 audit #2547 P2: zero cross-import mirrors,
zero byte-identical same-name pairs). The old `scanned >= 30` floor could
never be met again and, worse, conflated "surface legitimately empty" with
"guard blind".

Redesign (zero known_red debt, #2375 slice):
  1. LIVE arm — whatever mirror surface exists must have zero divergence
     (keeps catching any reintroduced split-brain pair);
  2. HERMETIC arm — a tmp_path fixture proves discovery is NOT blind:
     divergence detected, byte-parity accepted, canonical re-export accepted;
  3. guard self-test stays green.
Reintroduced byte-copies are additionally covered by
`ops/ci/detect_new_duplicates.py` (jscpd ratchet).
"""

from __future__ import annotations

from pathlib import Path

from ops.ci.core_gateway_parity_guard import REPO_ROOT, check_parity, run_self_test

_REEXPORT = "from core.services.shared_mod import *  # noqa: F401, F403"


def _fixture(root: Path, gateway_body: str) -> Path:
    """Build a minimal core/gateway mirror pair under COMMON_DOMAINS[0]."""
    # বাংলা: COMMON_DOMAINS[0] = apps/core/services ↔ apps/gateway/services।
    for tree in ("apps/core", "apps/gateway"):
        (root / tree / "services").mkdir(parents=True, exist_ok=True)
    (root / "apps/core" / "services" / "shared_mod.py").write_text(
        "VALUE = 1\n", encoding="utf-8"
    )
    (root / "apps/gateway" / "services" / "shared_mod.py").write_text(
        gateway_body, encoding="utf-8"
    )
    return root


def test_core_gateway_parity_zero_divergence():
    """Live arm: no split-brain drift among whatever mirrors exist today."""
    _scanned, violations = check_parity(REPO_ROOT)
    assert violations == [], f"Detected core-gateway divergence: {violations}"
    # `scanned` may legitimately be 0 (surface dissolved) — blindness is
    # proven hermetically below, not by a live count floor.


def test_core_gateway_parity_detects_divergence_hermetic(tmp_path: Path):
    """Hermetic arm: a divergent copy MUST be flagged (discovery not blind)."""
    scanned, violations = check_parity(_fixture(tmp_path, "VALUE = 2\n"))
    assert scanned == 1, "fixture pair must be discovered"
    assert any("shared_mod" in v for v in violations), violations


def test_core_gateway_parity_accepts_byte_parity_hermetic(tmp_path: Path):
    """Hermetic arm: a byte-identical mirror is the healthy state."""
    scanned, violations = check_parity(_fixture(tmp_path, "VALUE = 1\n"))
    assert scanned == 1
    assert violations == []


def test_core_gateway_parity_accepts_canonical_reexport_hermetic(tmp_path: Path):
    """Hermetic arm: gateway may re-export the core module instead of copying."""
    scanned, violations = check_parity(_fixture(tmp_path, _REEXPORT + "\n"))
    assert scanned == 1
    assert violations == []


def test_core_gateway_parity_self_test():
    assert run_self_test() == 0
