"""launch_package_guard (#1748): every package our configs *launch* must be a
real, verified package in scripts/ci/launch_packages.json — no phantom names
(supply-chain slopsquatting surface)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from scripts.ci import launch_package_guard as guard

ROOT = Path(__file__).resolve().parents[2]

_MANIFEST_OK = {"source": "https://example.com/pkg", "verified": "2026-01-01"}


def test_check_flags_unverified_launch_target() -> None:
    errors = guard.check({"npm:evil-pkg": ["core/example.py"]}, {})
    assert len(errors) == 1
    assert "UNVERIFIED" in errors[0]


def test_check_flags_stale_manifest_entry() -> None:
    errors = guard.check({}, {"npm:old-pkg": dict(_MANIFEST_OK)})
    assert len(errors) == 1
    assert "STALE" in errors[0]


def test_check_flags_incomplete_manifest_entry() -> None:
    errors = guard.check({"npm:ok-pkg": ["core/example.py"]}, {"npm:ok-pkg": {"source": ""}})
    assert any("INCOMPLETE" in e for e in errors)


def test_check_clean_when_found_matches_manifest() -> None:
    assert guard.check({"npm:ok-pkg": ["core/example.py"]}, {"npm:ok-pkg": dict(_MANIFEST_OK)}) == []


def test_self_test_passes() -> None:
    assert guard._self_test() == 0


def test_real_repo_check_passes() -> None:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "ci" / "launch_package_guard.py"), "--check"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-500:]
