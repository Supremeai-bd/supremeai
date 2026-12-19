"""Regression tests for honest, fail-closed wiring-atlas registry loading."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.ops import wiring_atlas

ROOT = Path(__file__).resolve().parents[2]


def test_cli_fails_closed_when_pyyaml_is_unavailable() -> None:
    code = (
        "import sys; sys.modules['yaml'] = None\n"
        "from scripts.ops.wiring_atlas import main\n"
        "raise SystemExit(main())\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 2
    assert "PyYAML is required" in result.stderr
    assert "zero services" not in result.stdout
    assert "Services Mapped: 0" not in result.stdout


def test_empty_service_mapping_is_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    registry_path = tmp_path / "service_registry.yaml"
    registry_path.write_text("services: {}\n", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "yaml", SimpleNamespace(safe_load=lambda _text: {"services": {}}))

    with pytest.raises(RuntimeError, match="non-empty 'services' mapping"):
        wiring_atlas.load_service_registry(registry_path)


def test_missing_service_registry_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="Service registry is missing"):
        wiring_atlas.load_service_registry(tmp_path / "missing.yaml")
