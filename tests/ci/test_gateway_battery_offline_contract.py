"""Regression contract for the #2266 PR-battery hang safeguards."""

from __future__ import annotations

import ast
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _workflow_step(workflow: dict, name: str) -> dict:
    for job in workflow["jobs"].values():
        for step in job.get("steps", []):
            if step.get("name") == name:
                return step
    raise AssertionError(f"workflow step not found: {name}")


def test_pr_battery_explicitly_disables_gateway_relay_inputs():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))
    step = _workflow_step(workflow, "Run Full Unit & Component Guard Battery")
    assert step["env"]["CORE_API_URL"] == ""
    assert step["env"]["SUPREMEAI_AGENT_TOOLS"] == ""


def test_previously_stalled_case_has_a_named_per_test_timeout():
    source = (ROOT / "apps/gateway/tests/test_docker_gateway_chat.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    target = next(
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "test_source_discovery_chat_consent_and_clarification_are_honest"
    )
    assert any(
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and isinstance(decorator.func.value, ast.Attribute)
        and isinstance(decorator.func.value.value, ast.Name)
        and decorator.func.value.value.id == "pytest"
        and decorator.func.value.attr == "mark"
        and decorator.func.attr == "timeout"
        and decorator.args
        and isinstance(decorator.args[0], ast.Constant)
        and decorator.args[0].value == 20
        for decorator in target.decorator_list
    ), "the previously measured hanging test must fail with its own 20s timeout"


def test_missing_coverage_diagnostic_reports_halt_before_symptom():
    # বাংলা: পুরনো একক coverage-gate step-এর বদলে এখন battery step status-json লেখে
    # (run_pytest_budgeted, stall-abort সহ) আর diagnose step-টা generic ::error-এর
    # আগে battery_status_summary চালায় — halt-before-symptom চুক্তি একই, ঠিকানা নতুন।
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))
    battery = _workflow_step(workflow, "Run Full Unit & Component Guard Battery")
    assert "--status-json /tmp/pr-battery-status.json" in battery["run"]
    assert "stall-abort" in battery["run"]
    step = _workflow_step(workflow, "Summarize failed PR battery cases for API-visible diagnostics")
    run = step["run"]
    assert run.index("battery_status_summary.py") < run.index("::error title=PR battery")
