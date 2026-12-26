"""Unit tests for ops/ci/check_render_config_drift.py pair-symmetry guard."""

from __future__ import annotations

from pathlib import Path

from ops.ci.check_render_config_drift import check_pair_symmetry


def test_pair_symmetry_passes_on_live_registry():
    assert check_pair_symmetry(Path("config/service_registry.yaml")) == []


def test_pair_symmetry_flags_mismatched_dockerfile_and_health(tmp_path: Path):
    reg = tmp_path / "service_registry.yaml"
    reg.write_text(
        "services:\n"
        "  a:\n"
        "    blue_green_pair: api\n"
        "    slot: blue\n"
        "    dockerfile: apps/gateway/Dockerfile\n"
        "    health_path: /healthz\n"
        "    readiness_path: /readyz\n"
        "  b:\n"
        "    blue_green_pair: api\n"
        "    slot: green\n"
        "    dockerfile: apps/core/Dockerfile\n"
        "    health_path: /health\n"
        "    readiness_path: /readyz\n",
        encoding="utf-8",
    )
    drift = check_pair_symmetry(reg)
    fields = {d["field"] for d in drift}
    assert fields == {"dockerfile", "health_path"}


def test_pair_symmetry_flags_missing_slot(tmp_path: Path):
    reg = tmp_path / "service_registry.yaml"
    reg.write_text(
        "services:\n"
        "  a:\n"
        "    blue_green_pair: worker\n"
        "    slot: blue\n"
        "    dockerfile: apps/core/Dockerfile\n"
        "    health_path: /health\n"
        "    readiness_path: /health\n",
        encoding="utf-8",
    )
    drift = check_pair_symmetry(reg)
    assert len(drift) == 1
    assert drift[0]["field"] == "slot_completeness"
