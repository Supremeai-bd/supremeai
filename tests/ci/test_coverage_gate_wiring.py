"""Coverage gate wiring (dead-code audit WIRE, 2026-12-07).

``ops/ci/coverage_quality_gate.py`` had no caller after ci.yml retired, and
after the backend/ → core/ rename most ``coverage_policy.yaml`` globs and the
``core/.coveragerc`` source list pointed at paths that no longer existed. The
nightly ``full-suite-ratchet`` job now measures ``--cov=core`` from the repo
root and runs the gate. These tests pin the three layers together so the same
silent drift cannot recur:

1. every policy glob matches at least one real production file;
2. ``.coveragerc`` measures ``core`` and its explicit omit paths exist;
3. the nightly job really passes ``--cov`` and runs the gate.

বাংলা মন্তব্য: glob কোনো ফাইলে না মিললে gate fail-closed হয় ঠিকই, কিন্তু সেটা রাতে ধরা পড়ত —
এই টেস্ট PR-এই ধরে।
"""

from __future__ import annotations

import configparser
import fnmatch
from pathlib import Path

import pytest
from nightly_ops_support import nightly_workflow  # noqa: E402 — split nightly workflow loader

yaml = pytest.importorskip("yaml")

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY = REPO_ROOT / "ops" / "ci" / "coverage_policy.yaml"
COVERAGERC = REPO_ROOT / "apps" / "core" / ".coveragerc"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ops-maintenance.yml"


def _production_files() -> list[str]:
    return [
        p.relative_to(REPO_ROOT).as_posix()
        for p in (REPO_ROOT / "apps" / "core").rglob("*.py")
        if "tests" not in p.relative_to(REPO_ROOT).parts and "__pycache__" not in p.parts
    ]


def _glob_matches(pattern: str, path: str) -> bool:
    # Same semantics as coverage_quality_gate.matches_pattern for repo-root paths.
    candidates = [path]
    if path.startswith("apps/core/"):
        candidates.append(path[len("apps/") :])
    for candidate in candidates:
        if pattern.endswith("/**"):
            base = pattern[:-3]
            if candidate == base or candidate.startswith(base + "/"):
                return True
        elif fnmatch.fnmatch(candidate, pattern):
            return True
    return False


def _policy() -> dict:
    return yaml.safe_load(POLICY.read_text(encoding="utf-8"))


@pytest.mark.parametrize("tier", ["critical", "important"])
def test_every_policy_glob_matches_a_real_file(tier: str) -> None:
    files = _production_files()
    dead = [g for g in _policy()[tier] if not any(_glob_matches(g, f) for f in files)]
    assert dead == [], f"{tier} globs match no production file (layout drift): {dead}"


def test_policy_globs_are_repo_root_relative() -> None:
    policy = _policy()
    for tier in ("critical", "important"):
        for glob in policy[tier]:
            assert glob.startswith("core/"), f"{tier} glob {glob!r} must be repo-root relative (core/...)"


def test_thresholds_present_for_every_tier() -> None:
    thresholds = _policy()["thresholds"]
    for tier in ("overall", "critical", "important"):
        assert isinstance(thresholds[tier]["pr"], (int, float))


def test_coveragerc_measures_core_from_repo_root() -> None:
    cfg = configparser.ConfigParser()
    cfg.read(COVERAGERC, encoding="utf-8")
    assert cfg.get("run", "source").split() == ["core"]
    explicit = [
        line.strip()
        for section in ("run", "report")
        for line in cfg.get(section, "omit", fallback="").splitlines()
        if line.strip() and "*" not in line
    ]
    missing = [
        p for p in explicit
        if not (REPO_ROOT / p).is_file()
        and not (REPO_ROOT / "apps" / p).is_file()
    ]
    assert missing == [], f"stale omit paths in core/.coveragerc: {missing}"


def test_nightly_full_suite_job_measures_and_gates_coverage() -> None:
    workflow = nightly_workflow()
    job = workflow["jobs"]["full-suite-ratchet"]
    runs = "\n".join(step.get("run", "") for step in job["steps"])
    assert "--cov=core --cov-config=apps/core/.coveragerc --cov-append" in runs
    assert "ops/ci/coverage_quality_gate.py /tmp/coverage.json ops/ci/coverage_policy.yaml" in runs
    gate_step = next(s for s in job["steps"] if "coverage_quality_gate.py" in s.get("run", ""))
    assert gate_step.get("if") == "always()"
