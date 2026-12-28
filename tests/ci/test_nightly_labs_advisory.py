"""Nightly labs advisory steps exist in secret-hygiene-guards (P5 wiring)."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/_nightly-monitors.yml"


def _steps():
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return doc["jobs"]["secret-hygiene-guards"]["steps"]


def test_nightly_labs_steps_present_after_surface_drift():
    steps = _steps()
    names = [s.get("name") for s in steps]
    assert "Verification labs (advisory)" in names
    assert "Detector measurement (advisory)" in names
    assert names.index("Repo surface drift (advisory)") < names.index("Verification labs (advisory)")
    assert names.index("Verification labs (advisory)") < names.index("Detector measurement (advisory)")


def test_labs_steps_are_advisory_and_run_the_right_scripts():
    by_name = {s.get("name"): s for s in _steps()}
    labs_run = by_name["Verification labs (advisory)"]["run"]
    measure_run = by_name["Detector measurement (advisory)"]["run"]
    assert "ops/ci/verification_labs.py --format md" in labs_run
    assert "ops/ci/measure_detectors.py --format md" in measure_run
    # Advisory: failure must not fail the report-only job
    assert "|| true" in labs_run and "|| true" in measure_run
    assert "GITHUB_STEP_SUMMARY" in labs_run and "GITHUB_STEP_SUMMARY" in measure_run
