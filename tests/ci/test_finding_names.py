"""`Finding` naming — the same simple record, declared 13 times independently.

Unlike the `InputSanitizer` collision (Issue #1102), these 13 classes genuinely
are the same *kind* of thing: a one-line static-analysis finding with a
severity, a message, and a location. They were not merged into one shared
dataclass, because they are 13 independent, standalone CLI scripts/modules that
never call each other and never pass a `Finding` across a module boundary —
merging them would buy nothing but a shared name, at the cost of every script
now depending on a module it has no other reason to import. The duplication was
harmless until something needed to search the codebase for "the finding
record" and got 13 answers.

One of the 13 stays `Finding`: `core/tools/gap_finder/models.py`, whose class
*is* imported by two sibling modules in the same package
(`core/tools/gap_finder/helpers.py`, `core/tools/gap_finder/scanner.py`) — it is
already the local single source of truth for that package, so renaming it would
be the only one of these thirteen renames with no reader benefit.

The other 12 are renamed for the checker that produces them.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "tests", "generated"}

RENAMED = {
    "scripts/validate_schemas.py": "SchemaValidationFinding",
    "scripts/advanced_analysis/pydantic_schema_consistency_checker.py": "PydanticConsistencyFinding",
    "scripts/advanced_analysis/config_single_source_enforcer.py": "ConfigSourceFinding",
    "scripts/advanced_analysis/error_handling_consistency_checker.py": "ErrorHandlingFinding",
    "scripts/quality/regression_scanner.py": "RegressionFinding",
    "scripts/ci/project_health_check.py": "HealthCheckFinding",
    "scripts/ci/autonomous_audit.py": "AutonomousAuditFinding",
    "scripts/governance/lint_plans.py": "PlanLintFinding",
    "scripts/ai/change_impact_detector.py": "ChangeImpactFinding",
    "scripts/ops/pre_merge_guard.py": "PreMergeFinding",
    "core/self_evolution/red_team_gate.py": "RedTeamFinding",
    "core/tools/gap_miner/tools/gap_miner.py": "GapMinerFinding",
}

# This one stays `Finding` on purpose — see the module docstring.
CANONICAL_WITHIN_PACKAGE = "core/tools/gap_finder/models.py"


def _classes(rel: str) -> set[str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}


@pytest.mark.tier1
def test_finding_is_declared_in_exactly_one_place_now():
    found = []
    for path in ROOT.rglob("*.py"):
        if any(p in SKIP_PARTS for p in path.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "Finding":
                found.append(str(path.relative_to(ROOT)))
    assert found == [CANONICAL_WITHIN_PACKAGE], (
        f"expected only {CANONICAL_WITHIN_PACKAGE} to declare `Finding`, found {found}"
    )


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", sorted(RENAMED.items()))
def test_each_checker_has_its_own_finding_name(rel, name):
    classes = _classes(rel)
    assert name in classes, f"{name} missing from {rel}"
    assert "Finding" not in classes, f"{rel} still declares a bare Finding"


@pytest.mark.tier1
def test_the_twelve_renamed_names_are_distinct():
    assert len(set(RENAMED.values())) == 12


@pytest.mark.tier1
def test_the_gap_finder_package_still_shares_its_own_finding():
    """The one class that legitimately stays canonical, because it is actually
    imported across module boundaries within its own package."""
    classes = _classes(CANONICAL_WITHIN_PACKAGE)
    assert "Finding" in classes
    helpers = (ROOT / "core/tools/gap_finder/helpers.py").read_text(encoding="utf-8")
    scanner = (ROOT / "core/tools/gap_finder/scanner.py").read_text(encoding="utf-8")
    assert "from .models import" in helpers and "Finding" in helpers
    assert "from .models import" in scanner and "Finding" in scanner


@pytest.mark.tier1
def test_the_two_test_modules_that_imported_the_old_name_were_updated():
    schemas_test = (ROOT / "tests/test_validate_schemas.py").read_text(encoding="utf-8")
    assert "SchemaValidationFinding as Finding" in schemas_test, (
        "tests/test_validate_schemas.py no longer aliases the rename"
    )
    audit_test = (ROOT / "tests/test_autonomous_audit.py").read_text(encoding="utf-8")
    assert "aa.AutonomousAuditFinding" in audit_test, (
        "tests/test_autonomous_audit.py still refers to the old module-qualified name"
    )


@pytest.mark.tier1
def test_none_of_the_renamed_checkers_import_from_each_other():
    """The whole justification for renaming instead of merging is that these
    scripts are independent. If one ever started importing another's Finding,
    that would be the signal to reconsider and actually consolidate."""
    for rel in RENAMED:
        src = (ROOT / rel).read_text(encoding="utf-8")
        for other_rel in RENAMED:
            if other_rel == rel:
                continue
            other_module = Path(other_rel).stem
            assert f"from {other_module} import" not in src, (
                f"{rel} imports from {other_rel} — these are no longer independent, "
                "reconsider consolidating into one canonical Finding"
            )


@pytest.mark.tier1
def test_project_health_check_placeholder_host_uses_urlparse(tmp_path: Path):
    """Ensure check_firebase_placeholder_urls validates parsed URL hostnames (CodeQL py/incomplete-url-substring-sanitization)."""
    from scripts.ci.project_health_check import Report, check_firebase_placeholder_urls

    fb = tmp_path / "firebase.json"
    fb.write_text(
        '{\n'
        '  "ok_path": "https://supremeai.studio/docs/example.com/guide",\n'
        '  "ok_lookalike": "https://notexample.com/api",\n'
        '  "bad_root": "https://example.com/api",\n'
        '  "bad_sub": "https://staging.example.com/v1"\n'
        '}\n',
        encoding="utf-8",
    )
    report = Report()
    check_firebase_placeholder_urls(tmp_path, report)
    lines = [f.line for f in report.findings if f.category == "firebase_placeholder_url"]
    assert lines == [4, 5]
