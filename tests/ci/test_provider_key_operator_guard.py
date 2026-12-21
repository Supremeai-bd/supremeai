"""#2596 E1 — operator-surface provider-key guard (#2566 invariant)."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
_GUARD_PATH = REPO_ROOT / "ops/ci/provider_key_operator_guard.py"

_spec = importlib.util.spec_from_file_location(
    "provider_key_operator_guard", _GUARD_PATH
)
guard = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
sys.modules["provider_key_operator_guard"] = guard
_spec.loader.exec_module(guard)


def test_real_repo_operator_surfaces_clean():
    """Post-E1 repo: .env.example, boot-critical list, specs demand no provider keys."""
    failures = guard.run_checks()
    assert failures == [], "\n".join(failures)


def test_env_example_provider_key_is_violation(tmp_path: Path):
    (tmp_path / ".env.example").write_text(
        "SUPREMEAI_API_KEY=\nGEMINI_API_KEY_10=\n", encoding="utf-8"
    )
    (tmp_path / "apps/core/configuration").mkdir(parents=True)
    failures = guard.check_env_example(tmp_path / ".env.example")
    assert len(failures) == 1
    assert "GEMINI_API_KEY_10" in failures[0]


def test_llm_critical_provider_key_is_violation(tmp_path: Path):
    cfg = tmp_path / "config_validator.py"
    cfg.write_text(
        '_LLM_CRITICAL_KEYS = [\n    "SUPREMEAI_API_KEY",\n    "OPENROUTER_API_KEY",\n]\n',
        encoding="utf-8",
    )
    failures = guard.check_config_validator(cfg)
    assert any("OPENROUTER_API_KEY" in f for f in failures)


def test_fix_suggestion_provider_instruction_is_violation(tmp_path: Path):
    cfg = tmp_path / "config_validator.py"
    cfg.write_text(
        '_LLM_CRITICAL_KEYS = [\n    "SUPREMEAI_API_KEY",\n]\n'
        "FIX_SUGGESTIONS = {\n"
        '    "openai_api_key": "Set OPENAI_API_KEY — get it from https://platform.openai.com",\n'
        "}\n",
        encoding="utf-8",
    )
    failures = guard.check_config_validator(cfg)
    assert any("FIX_SUGGESTIONS" in f for f in failures)


def test_specs_required_when_provider_demand_is_violation(tmp_path: Path):
    spec = tmp_path / "config_specs_data.json"
    spec.write_text(
        json.dumps([{"name": "ANY_KEY", "required_when": "env:GROQ_API_KEY"}]),
        encoding="utf-8",
    )
    failures = guard.check_specs_required_when(spec)
    assert len(failures) == 1
    assert "GROQ_API_KEY" in failures[0]


def test_classify_repo_buckets():
    """E1 audit: operator surface / test_ci_docs / server_side buckets exist."""
    report = guard.classify_repo(REPO_ROOT)
    assert set(report["counts"]) <= {"operator_violation", "operator_surface", "server_side", "test_ci_docs"}
    # every listed file must actually carry a provider key
    assert all(f["keys"] for f in report["files"])
    # operator surfaces must be clean on the real repo (guard passes)
    assert guard.run_checks() == []


def test_self_test_hermetic():
    assert guard._self_test() == 0
