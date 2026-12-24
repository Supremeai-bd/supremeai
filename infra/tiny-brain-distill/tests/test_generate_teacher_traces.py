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
