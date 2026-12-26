"""`Finding` naming — the same simple record, declared 13 times independently.

Unlike the `InputSanitizer` collision (Issue #1102), these 13 classes genuinely
are the same *kind* of thing: a one-line static-analysis finding with a
severity, a message, and a location. They were not merged into one shared
dataclass, because they are 13 independent, standalone CLI ops/modules that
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

The other 12 are renamed for the checker that produces them. (Several of those
scripts were later deleted as dead code; the list below holds the survivors.)
"""

from __future__ import annotations

from pathlib import Path

import pytest
from class_rename_support import ROOT, classes_in, modules_declaring

RENAMED = {
    "ops/validate_schemas.py": "SchemaValidationFinding",
    "ops/quality/regression_scanner.py": "RegressionFinding",
    "ops/governance/lint_plans.py": "PlanLintFinding",
    "apps/core/self_evolution/red_team_gate.py": "RedTeamFinding",
    "apps/core/tools/gap_miner/tools/gap_miner.py": "GapMinerFinding",
    "ops/lib/introspect_checks.py": "IntrospectFinding",
}

# This one stays `Finding` on purpose — see the module docstring.
CANONICAL_WITHIN_PACKAGE = "apps/core/tools/gap_finder/models.py"


@pytest.mark.tier1
def test_finding_is_declared_in_exactly_one_place_now():
    found = modules_declaring("Finding")
    assert found == [CANONICAL_WITHIN_PACKAGE], (
        f"expected only {CANONICAL_WITHIN_PACKAGE} to declare `Finding`, found {found}"
    )


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", sorted(RENAMED.items()))
def test_each_checker_has_its_own_finding_name(rel, name):
    classes = classes_in(rel)
    assert name in classes, f"{name} missing from {rel}"
    assert "Finding" not in classes, f"{rel} still declares a bare Finding"


@pytest.mark.tier1
def test_the_renamed_names_are_distinct():
    assert len(set(RENAMED.values())) == len(RENAMED)


@pytest.mark.tier1
def test_the_gap_finder_package_still_shares_its_own_finding():
    """The one class that legitimately stays canonical, because it is actually
    imported across module boundaries within its own package."""
    classes = classes_in(CANONICAL_WITHIN_PACKAGE)
    assert "Finding" in classes
    helpers = (ROOT / "apps/core/tools/gap_finder/helpers.py").read_text(encoding="utf-8")
    scanner = (ROOT / "apps/core/tools/gap_finder/scanner.py").read_text(encoding="utf-8")
    assert "from .models import" in helpers and "Finding" in helpers
    assert "from .models import" in scanner and "Finding" in scanner


@pytest.mark.tier1
def test_the_test_module_that_imported_the_old_name_was_updated():
    # autonomous_audit.py and its test were later deleted as dead code.
    schemas_test = (ROOT / "tests/test_validate_schemas.py").read_text(encoding="utf-8")
    assert "SchemaValidationFinding as Finding" in schemas_test, (
        "tests/test_validate_schemas.py no longer aliases the rename"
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
