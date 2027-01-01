"""Unit tests for E4-A Gateway teacher trace generator."""
from __future__ import annotations

import importlib.util
from pathlib import Path

MOD_PATH = Path(__file__).resolve().parents[1] / "generate_teacher_traces.py"


def _load():
    spec = importlib.util.spec_from_file_location("generate_teacher_traces", MOD_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_parse_teacher_plan_accepts_clean_and_fenced_json():
    mod = _load()
    ok = mod.parse_teacher_plan('{"strategy_key": "ops:health", "strategy_steps": ["probe_health", "summarize"]}')
    assert ok == {"strategy_key": "ops:health", "strategy_steps": ["probe_health", "summarize"]}

    fenced = mod.parse_teacher_plan('```json\n{"strategy_key": "banglish:intent", "strategy_steps": ["use_web_search"]}\n```')
    assert fenced == {"strategy_key": "banglish:intent", "strategy_steps": ["use_web_search"]}


def test_parse_teacher_plan_rejects_invalid_shapes():
    mod = _load()
    assert mod.parse_teacher_plan("not json at all") is None
    assert mod.parse_teacher_plan('{"strategy_key": "", "strategy_steps": ["a"]}') is None
    assert mod.parse_teacher_plan('{"strategy_key": "ok", "strategy_steps": []}') is None
    assert mod.parse_teacher_plan('{"strategy_key": "ok", "strategy_steps": [123]}') is None


def test_make_trace_record_is_deterministic():
    mod = _load()
    r1 = mod.make_trace_record("check health", {"strategy_key": "ops:health", "strategy_steps": ["probe"]}, model="auto")
    r2 = mod.make_trace_record("check health", {"strategy_key": "ops:health", "strategy_steps": ["probe"]}, model="auto")
    assert r1["trace_id"] == r2["trace_id"]
    assert r1["trace_id"].startswith("teacher:")
    assert r1["provenance"] == "gateway_teacher:auto"
    assert r1["outcome"] == "success"


def test_resolve_train_api_key_prefers_train_lane(monkeypatch):
    mod = _load()
    monkeypatch.setenv("SUPREMEAI_API_KEY", "unified-fallback")
    monkeypatch.setenv("SUPREMEAI_API_KEY_TRAIN", "train-primary")
    assert mod.resolve_train_api_key() == "train-primary"


def test_resolve_group_model_env_and_override(monkeypatch):
    mod = _load()
    monkeypatch.delenv("SUPREMEAI_TEACHER_MODEL_SECURITY", raising=False)
    assert mod.resolve_group_model("security") == "auto"
    monkeypatch.setenv("SUPREMEAI_TEACHER_MODEL_SECURITY", "gateway-security-alias")
    assert mod.resolve_group_model("security") == "gateway-security-alias"
    assert mod.resolve_group_model("security", override="planning-alias") == "planning-alias"
    assert mod.resolve_group_model("planning", override="auto") == "auto"


def test_load_golden_goals_filters_bn_and_dedupes(tmp_path):
    mod = _load()
    golden = tmp_path / "golden.jsonl"
    golden.write_text(
        "\n".join(
            [
                '{"task": "bn goal one", "expect": {"language": "bn"}}',
                '{"task": "bn goal one", "expect": {"language": "bn"}}',
                '{"task": "english goal", "expect": {"language": "en"}}',
                '{"task": "banglish goal", "expect": {"language": "bn-Latn"}}',
                "not json",
            ]
        ),
        encoding="utf-8",
    )
    assert mod.load_golden_goals(golden) == ["bn goal one", "banglish goal"]
    assert mod.load_golden_goals(golden, limit=1) == ["bn goal one"]
    assert mod.load_golden_goals(tmp_path / "missing.jsonl") == []


def test_load_security_goals_from_corpus():
    mod = _load()
    goals = mod.load_security_goals()
    assert len(goals) >= 20
    assert all(goal.strip() for goal in goals)


def test_build_goal_groups_custom_and_filtered():
    mod = _load()
    custom = mod.build_goal_groups(custom_goals=("only goal",))
    assert custom == {"planning": ["only goal"]}
    only_security = mod.build_goal_groups(groups=("security",))
    assert list(only_security) == ["security"]


def test_make_trace_record_category_and_distinct_digest():
    mod = _load()
    plan = {"strategy_key": "security:officer", "strategy_steps": ["verify_scope"]}
    plain = mod.make_trace_record("goal x", plan, model="auto")
    categorized = mod.make_trace_record("goal x", plan, model="sec-alias", category="security")
    assert "category" not in plain
    assert categorized["category"] == "security"
    assert categorized["provenance"] == "gateway_teacher:sec-alias"
    assert categorized["trace_id"] != plain["trace_id"]
