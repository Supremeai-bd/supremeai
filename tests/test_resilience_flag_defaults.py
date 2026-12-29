"""Resilience feature flags — default ON (২০২৬-১২-২৯ audit Cat6 P1)।

আগে failover / context compaction / budget downgrade তিনটাই env-opt-in
(default OFF) ছিল — কোড লেখা থাকলেও production-এ কখনো চলত না। এখন
explicit "0/false/no/off" ছাড়া সব চালু। এই টেস্ট প্রতিটা flag-এর
unset / on / off তিন অবস্থাই লক করে।
"""

from __future__ import annotations

import pytest

OFF_VALUES = ["0", "false", "no", "off", "OFF", " False "]
ON_VALUES = ["1", "true", "yes", "on", ""]


def _check(monkeypatch, env_name, getter):
    monkeypatch.delenv(env_name, raising=False)
    assert getter() is True  # unset = ON (audit P1)
    for value in ON_VALUES:
        monkeypatch.setenv(env_name, value)
        assert getter() is True, value
    for value in OFF_VALUES:
        monkeypatch.setenv(env_name, value)
        assert getter() is False, value
    monkeypatch.delenv(env_name, raising=False)


def test_llm_failover_default_on(monkeypatch):
    from core.llm.llm_gateway.retry_failover import _feature_enabled

    _check(monkeypatch, "SUPREMEAI_LLM_FAILOVER_ENABLED", _feature_enabled)


def test_context_engine_default_on(monkeypatch):
    from core.knowledge.context_compaction import _feature_enabled

    _check(monkeypatch, "SUPREMEAI_CONTEXT_ENGINE_ENABLED", _feature_enabled)


def test_context_packets_default_on(monkeypatch):
    from core.orchestration.context_packets import context_packets_enabled

    _check(monkeypatch, "SUPREMEAI_CONTEXT_ENGINE_ENABLED", context_packets_enabled)


def test_agent_spill_default_on(monkeypatch):
    from core.agents.runtime.agent_chat_loop import _spill_enabled

    _check(monkeypatch, "SUPREMEAI_CONTEXT_ENGINE_ENABLED", _spill_enabled)


def test_budget_downgrade_default_on(monkeypatch):
    from core.llm.llm_gateway.budget_router import downgrade_enabled

    _check(monkeypatch, "SUPREMEAI_BUDGET_DOWNGRADE_ENABLED", downgrade_enabled)
    # env-mapping প্যারামিটারও একই semantics মানে
    assert downgrade_enabled({}) is True
    assert downgrade_enabled({"SUPREMEAI_BUDGET_DOWNGRADE_ENABLED": "off"}) is False
    assert downgrade_enabled({"SUPREMEAI_BUDGET_DOWNGRADE_ENABLED": "1"}) is True


def test_loop_guard_default_on(monkeypatch):
    """LoopGuard (tool_loop surface + module) — audit P1 triage: default ON।"""
    from core.agents.runtime.loop_guard import _feature_enabled as mod_enabled
    from core.tool_loop import loop_guard_enabled

    _check(monkeypatch, "SUPREMEAI_LOOP_GUARD_ENABLED", mod_enabled)
    _check(monkeypatch, "SUPREMEAI_LOOP_GUARD_ENABLED", loop_guard_enabled)


def test_adoption_module_flags_default_on(monkeypatch):
    """Dormant adoption modules (audit P1 triage): production wiring এখনো নেই,
    কিন্তু pattern consistent রাখা — default ON, explicit off-এ বন্ধ।"""
    from core.agents.skill_catalog import _feature_enabled as skill_enabled
    from core.jobs.runtime import _feature_enabled as jobs_enabled
    from core.knowledge.workspace_context import _feature_enabled as ws_enabled

    _check(monkeypatch, "SUPREMEAI_SKILL_CATALOG_ENABLED", skill_enabled)
    _check(monkeypatch, "SUPREMEAI_WORKSPACE_CONTEXT_ENABLED", ws_enabled)
    _check(monkeypatch, "SUPREMEAI_JOBS_ENABLED", jobs_enabled)
