"""`ReportGenerator` × 4 — four independent CLI scripts' own report builders (#1102).

Four standalone scripts declared `ReportGenerator`, each building a report for
its own checker and never importing another's:

    scripts/advanced_analysis/llm_cost_projector.py              -> LlmCostReportGenerator
    scripts/testing/test_security.py                             -> SecurityAuditReportGenerator
    scripts/advanced_analysis/error_handling_consistency_checker.py -> ErrorHandlingReportGenerator
    scripts/testing/test_runners.py                               -> TestRunReportGenerator

Same reasoning as the `Finding` cluster (#1102): these are independent CLI
tools with zero cross-imports, so renaming rather than merging keeps "find the
cost-projector's report builder" resolving to one answer instead of four,
without forcing every script to depend on a module it has no other reason to
import. (Supersedes PR #1235 — same renames, AST-scan helpers shared via
`tests/ci/class_rename_support.py` so the duplicate-regression guard stays green.)
"""

from __future__ import annotations

import subprocess
import sys

import pytest
from class_rename_support import (
    ROOT,
    classes_in,
    cross_imports,
    modules_declaring,
)

RENAMED = {
    "scripts/advanced_analysis/llm_cost_projector.py": "LlmCostReportGenerator",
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
def test_the_four_names_are_distinct():
    assert len(set(RENAMED.values())) == 4


@pytest.mark.tier1
def test_none_of_the_renamed_scripts_import_from_each_other():
    assert cross_imports(RENAMED) == [], "renamed ReportGenerator scripts are no longer independent"


@pytest.mark.tier1
def test_llm_cost_projector_still_runs_its_cli():
    """The rename must not break the one script with no import-path quirks."""
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/advanced_analysis/llm_cost_projector.py"), "--help"],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "LLM Cost Projector" in result.stdout or "llm_cost_projector" in result.stdout.lower()
