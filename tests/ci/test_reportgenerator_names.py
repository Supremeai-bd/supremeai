"""`ReportGenerator` × 4 — independent CLI scripts' own report builders (#1102).

Four standalone scripts declared `ReportGenerator`, each building a report for
its own checker and never importing another's:

    scripts/testing/test_security.py                             -> SecurityAuditReportGenerator
    scripts/advanced_analysis/error_handling_consistency_checker.py -> ErrorHandlingReportGenerator
    scripts/testing/test_runners.py                               -> TestRunReportGenerator

Same reasoning as the `Finding` cluster (#1102): these are independent CLI
tools with zero cross-imports, so renaming rather than merging keeps "find the
cost-projector's report builder" resolving to one answer instead of four,
without forcing every script to depend on a module it has no other reason to
import. (llm_cost_projector.py was later deleted as dead code; three remain.
Supersedes PR #1235 — same renames, AST-scan helpers shared via
`tests/ci/class_rename_support.py` so the duplicate-regression guard stays green.)
"""

from __future__ import annotations

import pytest
from class_rename_support import (
    classes_in,
    cross_imports,
    modules_declaring,
)

RENAMED = {
    "scripts/testing/test_security.py": "SecurityAuditReportGenerator",
    "scripts/advanced_analysis/error_handling_consistency_checker.py": "ErrorHandlingReportGenerator",
    "scripts/testing/test_runners.py": "TestRunReportGenerator",
}


@pytest.mark.tier1
def test_report_generator_is_declared_nowhere_any_more():
    found = modules_declaring("ReportGenerator")
    assert found == [], f"ReportGenerator declared again in {found}"


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", sorted(RENAMED.items()))
def test_each_checker_has_its_own_report_generator_name(rel, name):
    classes = classes_in(rel)
    assert name in classes, f"{name} missing from {rel}"
    assert "ReportGenerator" not in classes, f"{rel} still declares a bare ReportGenerator"


@pytest.mark.tier1
def test_the_renamed_names_are_distinct():
    assert len(set(RENAMED.values())) == len(RENAMED)


@pytest.mark.tier1
def test_none_of_the_renamed_scripts_import_from_each_other():
    assert cross_imports(RENAMED) == [], "renamed ReportGenerator scripts are no longer independent"

