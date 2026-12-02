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
import.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "tests", "generated"}

RENAMED = {
    "scripts/advanced_analysis/llm_cost_projector.py": "LlmCostReportGenerator",
    "scripts/testing/test_security.py": "SecurityAuditReportGenerator",
    "scripts/advanced_analysis/error_handling_consistency_checker.py": "ErrorHandlingReportGenerator",
    "scripts/testing/test_runners.py": "TestRunReportGenerator",
}


def _classes(rel: str) -> set[str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}


@pytest.mark.tier1
def test_report_generator_is_declared_nowhere_any_more():
    found = []
    for path in ROOT.rglob("*.py"):
        if any(p in SKIP_PARTS for p in path.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "ReportGenerator":
                found.append(str(path.relative_to(ROOT)))
    assert found == [], f"ReportGenerator declared again in {found}"


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", sorted(RENAMED.items()))
def test_each_checker_has_its_own_report_generator_name(rel, name):
    classes = _classes(rel)
    assert name in classes, f"{name} missing from {rel}"
    assert "ReportGenerator" not in classes, f"{rel} still declares a bare ReportGenerator"


@pytest.mark.tier1
def test_the_four_names_are_distinct():
    assert len(set(RENAMED.values())) == 4


@pytest.mark.tier1
def test_none_of_the_renamed_scripts_import_from_each_other():
    """Same justification as the Finding cluster: these are independent. If one
    ever started importing another's ReportGenerator, that would be the signal
    to reconsider consolidating instead of renaming."""
    for rel in RENAMED:
        src = (ROOT / rel).read_text(encoding="utf-8")
        for other_rel in RENAMED:
            if other_rel == rel:
                continue
            other_module = Path(other_rel).stem
            assert f"from {other_module} import" not in src, (
                f"{rel} imports from {other_rel} — these are no longer independent"
            )


@pytest.mark.tier1
def test_llm_cost_projector_still_runs_its_cli():
    """Confirms the rename didn't break the one script with no import-path
    quirks in this sandbox — the strongest available runtime check."""
    import subprocess
    result = subprocess.run(
        ["python3", str(ROOT / "scripts/advanced_analysis/llm_cost_projector.py"), "--help"],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "LLM Cost Projector" in result.stdout or "llm_cost_projector" in result.stdout.lower()
