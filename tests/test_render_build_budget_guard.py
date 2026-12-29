"""#2370: Offline contract tests for Render build budget & quota guards.

# বাংলা মন্তব্য (#2370): render.yaml-এ autoDeploy: false — GitHub Actions নিজেই
# সিলেক্টিভ ডিপ্লয় চালায়। আগের render_build_budget_guard.py প্রতি রাতে বাজেটের
# নিচে (বা API ত্রুটিতে 0.0 পেলে) autoDeploy='yes' ফিরিয়ে দিত, ফলে সব main কমিটে
# অপ্রয়োজনীয় বিল্ড চলত। এই টেস্টগুলো সেই রিগ্রেশন, API-ত্রুটির সৎ UNKNOWN রিপোর্ট,
# api/brain কভারেজ, এবং _nightly-audits.yml-এর env/PyYAML ওয়্যারিং পিন করে।
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from unittest import mock

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
BUDGET_PATH = REPO_ROOT / "ops" / "ci" / "render_build_budget_guard.py"
QUOTA_PATH = REPO_ROOT / "ops" / "ci" / "render_build_quota_guard.py"
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "_nightly-audits.yml"
REGISTRY_PATH = REPO_ROOT / "config" / "service_registry.yaml"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _clear_render_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("RENDER_"):
            monkeypatch.delenv(key, raising=False)


def _one_service_fixture(monkeypatch: pytest.MonkeyPatch, budget, *, auto_deploy: str, measured: float | None):
    _clear_render_env(monkeypatch)
    monkeypatch.setenv("RENDER_API_KEY_5", "tok-api")
    monkeypatch.setenv("RENDER_API_SERVICE_ID", "srv-api-live")
    toggles: list[tuple[str, bool]] = []
    monkeypatch.setattr(budget, "get_service_info", lambda _k, _s: {"autoDeploy": auto_deploy})
    monkeypatch.setattr(budget, "_measure_monthly_build_minutes", lambda _k, _s: measured)
    monkeypatch.setattr(
        budget,
        "set_auto_deploy",
        lambda _k, sid, enable: toggles.append((sid, enable)) or True,
    )
    return toggles


def test_under_threshold_never_enables_auto_deploy(monkeypatch: pytest.MonkeyPatch) -> None:
    budget = _load(BUDGET_PATH, "budget_guard_no_restore")
    toggles = _one_service_fixture(monkeypatch, budget, auto_deploy="no", measured=120.0)
    results = budget.run_guard(threshold=450.0)
    # বাংলা: blue/green split-এর পর প্রথম কভার-করা role-ই api_blue; env-নির্ভর
    # resolve-এ বাকি সব সৎ-স্কিপ হয় (fixture শুধু RENDER_API_SERVICE_ID দেয়)।
    assert list(results) == ["api_blue"]
    assert results["api_blue"] == {
        "name": "supremeai-api-blue",
        "minutes_used": 120.0,
        "auto_deploy": "no",
        "action": "none",
    }
    assert toggles == []


def test_under_threshold_with_enabled_auto_deploy_reports_drift_without_mutation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    budget = _load(BUDGET_PATH, "budget_guard_drift")
    toggles = _one_service_fixture(monkeypatch, budget, auto_deploy="yes", measured=42.5)
    results = budget.run_guard(threshold=450.0)
    assert results["api_blue"]["action"] == "auto_deploy_drift"
    assert toggles == []
    assert "::warning::[api_blue] supremeai-api-blue has native autoDeploy='yes'" in capsys.readouterr().out


def test_over_threshold_disables_enabled_auto_deploy(monkeypatch: pytest.MonkeyPatch) -> None:
    budget = _load(BUDGET_PATH, "budget_guard_disable")
    toggles = _one_service_fixture(monkeypatch, budget, auto_deploy="yes", measured=450.0)
    results = budget.run_guard(threshold=450.0)
    assert results["api_blue"]["action"] == "disabled"
    assert toggles == [("srv-api-live", False)]


def test_api_error_records_unknown_and_skips_mutation(monkeypatch: pytest.MonkeyPatch) -> None:
    budget = _load(BUDGET_PATH, "budget_guard_api_err")
    toggles = _one_service_fixture(monkeypatch, budget, auto_deploy="no", measured=None)
    results = budget.run_guard(threshold=450.0)
    assert results["api_blue"] == {
        "name": "supremeai-api-blue",
        "minutes_used": None,
        "auto_deploy": "no",
        "action": "skipped_api_error",
    }
    assert toggles == []


def test_measure_returns_none_while_calculate_keeps_zero_contract() -> None:
    budget = _load(BUDGET_PATH, "budget_guard_measure_err")

    class BoomClient:
        def __init__(self, api_key=None):
            pass

        def paginate(self, path, page_size=100, max_pages=10):
            raise RuntimeError("render unreachable")

    with mock.patch.object(budget, "RenderClient", BoomClient):
        assert budget._measure_monthly_build_minutes("tok", "srv-x") is None
        assert budget.calculate_monthly_build_minutes("tok", "srv-x") == 0.0


def test_services_cover_all_non_runner_render_roles_and_canonical_id_precedence() -> None:
    budget = _load(BUDGET_PATH, "budget_guard_roles")
    registry = yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8"))["services"]
    expected_roles = {
        role for role, spec in registry.items()
        if spec.get("platform") == "render" and role != "ci-runner"
    }
    assert {entry["role"] for entry in budget.SERVICES} == expected_roles
    api_entry = next(entry for entry in budget.SERVICES if entry["role"] == "api_blue")
    assert api_entry == {
        "role": "api_blue",
        "name": "supremeai-api-blue",
        "svc_env": "RENDER_API_SERVICE_ID",
        "default_svc": None,
    }
    core_entry = next(entry for entry in budget.SERVICES if entry["role"] == "api_green")
    resolved = budget._resolve_service_id(
        core_entry,
        registry,
        {"RENDER_CORE_SERVICE_ID": "srv-canon", "RENDER_PRIMARY_SVC_ID": "srv-legacy"},
    )
    assert resolved == "srv-canon"


def test_nightly_audits_wires_pyyaml_keys_and_not_cancelled() -> None:
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["platform-sweep"]["steps"]
    step = next(s for s in steps if "render_build_budget_guard.py" in (s.get("run") or ""))
    assert "!cancelled()" in str(step.get("if", ""))
    assert "PyYAML==6.0.3" in step["run"]
    env = step.get("env") or {}
    for required_key in (
        "RENDER_API_KEY_1",
        "RENDER_API_KEY_2",
        "RENDER_API_KEY_3",
        "RENDER_API_KEY_5",
        "RENDER_API_KEY_6",
        "RENDER_API_PAYKARI",
        "RENDER_CORE_SERVICE_ID",
        "RENDER_WORKER_SERVICE_ID",
        "RENDER_SCRAPER_SERVICE_ID",
        "RENDER_MCP_SERVICE_ID",
        "RENDER_API_SERVICE_ID",
        "RENDER_BRAIN_SERVICE_ID",
    ):
        assert required_key in env, f"missing env wiring: {required_key}"
    assert "vars.RENDER_CORE_SERVICE_ID" in env["RENDER_CORE_SERVICE_ID"]
    assert "vars.RENDER_API_SERVICE_ID" in env["RENDER_API_SERVICE_ID"]
    assert "vars.RENDER_BRAIN_SERVICE_ID" in env["RENDER_BRAIN_SERVICE_ID"]


def test_quota_guard_maps_brain_and_prefers_os_environ_over_dotenv() -> None:
    quota = _load(QUOTA_PATH, "quota_guard_brain")
    assert quota.SERVICE_ROLE_MAP["supremeai-brain"] == "brain"
    assert quota.SERVICE_ROLE_MAP["supremeai-tiny-brain"] == "brain"
    source = QUOTA_PATH.read_text(encoding="utf-8")
    assert "{**load_env(), **os.environ}" in source
    assert "{**os.environ, **load_env()}" not in source
