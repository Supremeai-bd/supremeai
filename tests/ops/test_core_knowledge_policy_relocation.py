"""Phase 3: knowledge ও policy flat module-দের domain relocation contract।

# বাংলা মন্তব্য: পুরোনো import path ভাঙা যাবে না — তাই এখানে module identity,
# canonical file location এবং আসল behavior তিনটিই একসাথে যাচাই করা হয়।
"""
from __future__ import annotations

import importlib
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

RELOCATIONS = {
    "core.knowledge_base": ("core.knowledge.memory_vault", "apps/core/knowledge"),
    "core.knowledge_contract": ("core.knowledge.contract", "apps/core/knowledge"),
    "core.knowledge_facade": ("core.knowledge.facade", "apps/core/knowledge"),
    "core.action_policy": ("core.policy.action_policy", "apps/core/policy"),
    "core.execution_policy": ("core.policy.execution_policy", "apps/core/policy"),
    "core.effective_policy": ("core.policy.effective_policy", "apps/core/policy"),
    "core.task_policy": ("core.policy.task_policy", "apps/core/policy"),
}

PUBLIC_SYMBOLS = {
    "core.knowledge.memory_vault": ("get_from_memory", "save_to_memory", "MEMORY_FILE_PATH"),
    "core.knowledge.contract": ("KnowledgeRequest", "KnowledgeContractError", "request_from_user"),
    "core.knowledge.facade": ("KnowledgeFacade", "ask_legacy"),
    "core.policy.action_policy": ("ActionMode", "ActionDefinition", "get_action_definition"),
    "core.policy.execution_policy": ("RoutingExecutionMode", "TaskClass", "ProviderBudget"),
    "core.policy.effective_policy": ("EffectivePolicy", "policy_store", "get_effective_policy"),
    "core.policy.task_policy": ("TaskPolicyDecision", "evaluate_goal"),
}


@pytest.mark.parametrize("legacy,canonical_pkg", [(k, v[0]) for k, v in RELOCATIONS.items()])
def test_legacy_path_is_the_same_module_object(legacy, canonical_pkg):
    canonical, expected_dir = RELOCATIONS[legacy]
    legacy_mod = importlib.import_module(legacy)
    canonical_mod = importlib.import_module(canonical)
    assert legacy_mod is canonical_mod
    assert Path(canonical_mod.__file__).resolve().is_relative_to(ROOT / expected_dir)


@pytest.mark.parametrize("module_name", list(PUBLIC_SYMBOLS))
def test_public_symbols_survive_relocation(module_name):
    mod = importlib.import_module(module_name)
    for symbol in PUBLIC_SYMBOLS[module_name]:
        assert hasattr(mod, symbol), f"{module_name}.{symbol} lost"


def test_memory_vault_roundtrip_through_legacy_path(tmp_path, monkeypatch):
    canonical = importlib.import_module("core.knowledge.memory_vault")
    legacy = importlib.import_module("core.knowledge_base")
    vault = tmp_path / "memory_vault.json"
    vault.write_text("{}")
    monkeypatch.setattr(canonical, "MEMORY_FILE_PATH", str(vault))

    legacy.save_to_memory("prompt", "solution", user_id="tenant-a")
    assert canonical.get_from_memory("prompt", user_id="tenant-a") == "solution"


@pytest.mark.parametrize("override", [False, True])
def test_memory_vault_base_dir_stays_repo_root_or_respects_override(tmp_path, override):
    # Import-time configuration must be tested in a fresh process, regardless of
    # the runner's environment, without writing to the real repository or vault.
    import subprocess
    import sys

    env = os.environ.copy()
    env.pop("SUPREMEAI_BASE_DIR", None)
    env.pop("SUPREMEAI_MEMORY_FILE_PATH", None)
    env["SUPREMEAI_DATA_DIR"] = str(tmp_path / "data")
    # বাংলা: monorepo-তে `core.*` import-root হলো apps/ — subprocess-এ PYTHONPATH
    # না দিলে `from core.knowledge...` ModuleNotFoundError হত (আগে নীরব লাল)।
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT), str(ROOT / "apps"), str(ROOT / "apps" / "core")]
        + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
    )
    expected = tmp_path / "explicit-base" if override else ROOT
    if override:
        env["SUPREMEAI_BASE_DIR"] = str(expected)
    result = subprocess.run(
        [sys.executable, "-c", "from core.knowledge.memory_vault import BASE_DIR; print(BASE_DIR)"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30, check=True,
    )
    assert Path(result.stdout.strip().splitlines()[-1]).resolve() == expected.resolve()


def test_task_policy_keeps_manual_finance_guard():
    policy = importlib.import_module("core.policy.task_policy")
    decision = policy.evaluate_goal("please pay the invoice now")
    assert decision.allowed is False
    assert decision.risk == "manual"
    assert decision.action == "payment"
