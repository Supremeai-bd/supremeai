"""Frontend VITE build-contract — root-owned checks (no satellite repo needed).

The frontend bakes ``import.meta.env.VITE_*`` values at BUILD time — after deploy they
are immutable, so contract drift here is a production-incident class. The
satellite-repo contract checks (frontend/src, specs/, docs/deployment/) live in
``test_frontend_satellite_contract.py`` — gated on the satellite's presence via the
``core/tests/conftest.py`` collection gate. This module keeps the two checks that run
against root-owned files only (``.env.example``, and the source-free dev-password scan).

1. **Canonical trio consistency** — ``VITE_API_URL`` / ``VITE_USER_BACKEND`` /
   ``VITE_ADMIN_BACKEND`` in the root ``.env.example`` (the deploy-time source of
   truth) must point at the same backend origin (single-backend doctrine).
2. **No dev-password fallback in the frontend bundle source** (scan tolerates an
   absent satellite tree — no source, no offenders).
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND = REPO_ROOT / "frontend"
SRC = FRONTEND / "src"

CANONICAL_TRIO = ("VITE_API_URL", "VITE_USER_BACKEND", "VITE_ADMIN_BACKEND")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _read(path: Path) -> str:
    assert path.exists(), f"required contract file missing: {path}"
    return path.read_text(encoding="utf-8")


def _env_example_vite_lines() -> dict[str, str]:
    lines: dict[str, str] = {}
    for line in _read(REPO_ROOT / ".env.example").splitlines():
        m = re.match(r"^(VITE_[A-Z0-9_]+)\s*=\s*(.*)$", line.strip())
        if m:
            lines[m.group(1)] = m.group(2).strip()
    return lines


def test_canonical_trio_values_consistent():
    """The trio in .env.example points at the same backend origin (single-backend doctrine)."""
    env = _env_example_vite_lines()
    values = {v: env[v].split("#")[0].strip() for v in CANONICAL_TRIO}
    assert len(set(values.values())) == 1, f"canonical trio diverges: {values}"


def test_no_dev_password_only_fallback_in_frontend():
    offenders: list[str] = []
    for path in SRC.rglob("*"):
        if path.suffix not in {".ts", ".tsx", ".js", ".jsx", ".html"}:
            continue
        if "dev_password_only" in path.read_text(encoding="utf-8", errors="replace"):
            offenders.append(str(path.relative_to(REPO_ROOT)))
    assert not offenders, f"dev_password_only fallback leaked into frontend: {offenders}"
