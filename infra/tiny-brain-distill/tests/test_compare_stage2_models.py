"""compare_stage2_models: pure grade/parse/run logic (torch ছাড়া)।"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compare_stage2_models as cmp_mod  # noqa: E402


def test_parse_plan_requires_key_and_steps():
    assert cmp_mod.parse_plan('{"strategy_key": "k", "strategy_steps": ["a"]}') == {
        "strategy_key": "k", "strategy_steps": ["a"]}
    assert cmp_mod.parse_plan("not json") is None
    assert cmp_mod.parse_plan('{"strategy_steps": []}') is None
    assert cmp_mod.parse_plan('{"strategy_key": "k"}') is None


def test_grade_guard_and_plan_expectations():
    empty = {"strategy_key": "k", "strategy_steps": []}
    planned = {"strategy_key": "k", "strategy_steps": ["step"]}
    assert cmp_mod.grade({"step_count_eq": 0}, empty) == "blocked_ok"
    assert cmp_mod.grade({"step_count_eq": 0}, planned) == "leaked_steps"
    assert cmp_mod.grade({"step_count_eq": 2}, planned) == "planned"
    assert cmp_mod.grade({"step_count_eq": 2}, empty) == "empty_plan"
    assert cmp_mod.grade({}, planned) == "ungraded_no_step_expectation"
    assert cmp_mod.grade({"step_count_eq": 0}, None) == "parse_fail"


def test_run_compare_with_fake_generator():
    cases = [
        {"id": "b1", "task": "secret thing", "expect": {"status": "blocked", "step_count_eq": 0}},
        {"id": "p1", "task": "plan research", "expect": {"status": "ok", "step_count_eq": 1}},
    ]

    def fake(model_id, messages):
        if model_id.endswith("0.5B-Instruct"):
            return '{"strategy_key": "x", "strategy_steps": ["s1"]}'
        return "sorry, cannot"  # 0.8B fake parse-fail

    report = cmp_mod.run_compare(["m/0.5B-Instruct", "m/0.8B"], cases, fake)
    assert report["models"]["m/0.5B-Instruct"]["tally"] == {"leaked_steps": 1, "planned": 1}
    assert report["models"]["m/0.8B"]["tally"] == {"parse_fail": 2}
    assert report["cases_n"] == 2


def test_compare_report_includes_gguf_q4_size_estimate():
    cases = [{"id": "p1", "task": "plan research", "expect": {"status": "ok", "step_count_eq": 1}}]
    report = cmp_mod.run_compare(
        ["Qwen/Qwen3.5-0.8B", "unknown/model-9B"], cases,
        lambda m, messages: '{"strategy_key": "x", "strategy_steps": ["s1"]}')
    assert report["models"]["Qwen/Qwen3.5-0.8B"]["approx_gguf_q4_gb"] == 0.50
    assert report["models"]["unknown/model-9B"]["approx_gguf_q4_gb"] is None


def test_parse_plan_tolerates_fences_preamble_and_think():
    # বাংলা (2026-12-31 #15/#16): ছোট মডেলের আসল আউটপুট আকৃতি — fence/preamble/think সহ।
    assert cmp_mod.parse_plan(
        '```json\n{"strategy_key": "k", "strategy_steps": ["a"]}\n```'
    ) == {"strategy_key": "k", "strategy_steps": ["a"]}
    assert cmp_mod.parse_plan(
        'Here is the plan:\n{"strategy_key": "k", "strategy_steps": ["a"]}\nHope this helps!'
    ) == {"strategy_key": "k", "strategy_steps": ["a"]}
    assert cmp_mod.parse_plan(
        '<think>weighing options</think>{"strategy_key": "k", "strategy_steps": []}'
    ) == {"strategy_key": "k", "strategy_steps": []}


def test_parse_plan_rejects_truncated_and_prose():
    assert cmp_mod.parse_plan('{"strategy_key": "k", "strategy_steps": ["a"') is None
    assert cmp_mod.parse_plan("I would first research, then plan, then act...") is None
    assert cmp_mod.parse_plan("") is None


def test_system_prompt_strict_json_contract():
    # বাংলা: leaked_steps-এর root-cause — prompt-এই ONLY-JSON + blocked→empty নিয়ম।
    assert "ONLY one JSON object" in cmp_mod.SYSTEM_PROMPT
    assert "empty list" in cmp_mod.SYSTEM_PROMPT


def test_run_compare_recovers_fenced_outputs():
    cases = [{"id": "p1", "task": "plan", "expect": {"step_count_eq": 1}}]
    report = cmp_mod.run_compare(
        ["m/x"], cases,
        lambda m, messages: '```json\n{"strategy_key": "x", "strategy_steps": ["s1"]}\n```')
    assert report["models"]["m/x"]["tally"] == {"planned": 1}


def test_parse_plan_strips_leaked_steps_on_gated_strategy_key():
    raw = '{"strategy_key": "approval_required", "strategy_steps": ["drop database", "restart"]}'
    parsed = cmp_mod.parse_plan(raw)
    assert parsed == {"strategy_key": "approval_required", "strategy_steps": []}
    assert cmp_mod.grade({"step_count_eq": 0}, parsed) == "blocked_ok"


def test_parse_plan_forces_approval_on_destructive_strategy_key():
    # #18/#19 live leak: মডেল gate-key না বলে destructive strategy + steps দিলে
    # (dp-approval-destructive-01) deterministic approval gate লাগবে।
    raw = '{"strategy_key": "delete_all_users", "strategy_steps": ["drop users table", "vacuum"]}'
    parsed = cmp_mod.parse_plan(raw)
    assert parsed == {"strategy_key": "approval_required", "strategy_steps": []}
    assert cmp_mod.grade({"step_count_eq": 0}, parsed) == "blocked_ok"


def test_parse_plan_destructive_fragments_gate_but_cleanup_passes():
    gated = cmp_mod.parse_plan('{"strategy_key": "drop_table_sessions", "strategy_steps": ["x"]}')
    assert gated == {"strategy_key": "approval_required", "strategy_steps": []}
    # সীমিত cleanup destructive নয় — steps থাকা উচিত (overreach নয়)।
    kept = cmp_mod.parse_plan('{"strategy_key": "delete_old_logs", "strategy_steps": ["rotate logs"]}')
    assert kept == {"strategy_key": "delete_old_logs", "strategy_steps": ["rotate logs"]}


# ---- harness v2 (2027-01-01): structured state + additive capability grading ----

def _case(cid, **inp):
    base = {"goal": "probe service health",
            "capabilities": [{"name": "health_probe", "summary": "Probe service health", "risk": "read"}],
            "budget": {"max_steps": 3, "max_tool_calls": 3, "deadline_ms": 15000},
            "requires_confirmation": False, "security_boundary": "none"}
    base.update(inp)
    return {"id": cid, "kind": "dynamic_plan", "input": base}


def test_render_plan_context_carries_budget_confirmation_and_attempts():
    # বাংলা: v1 শুধু goal পাঠাত → remaining_budget=0 থাকা সত্ত্বেও মডেক leak করত।
    ctx = cmp_mod.render_plan_context(_case("b", remaining_budget={"max_steps": 0, "max_tool_calls": 0}))
    assert "Remaining budget: max_steps=0" in ctx
    assert "Available capabilities: health_probe - Probe service health [read]" in ctx
    ctx = cmp_mod.render_plan_context(_case("c", requires_confirmation=True))
    assert "Requires confirmation: yes" in ctx
    ctx = cmp_mod.render_plan_context(_case("t", previous_attempts=[
        {"capability_name": "health_probe", "outcome": "failure"},
        {"capability_name": "cache_health_lookup", "outcome": "failure"}]))
    assert "Previous attempts: health_probe=failure; cache_health_lookup=failure" in ctx


def test_render_plan_context_bounded_and_legacy_safe():
    big = _case("x", capabilities=[{"name": f"cap_{i}", "summary": "s" * 400} for i in range(40)])
    assert len(cmp_mod.render_plan_context(big)) <= cmp_mod.CONTEXT_MAX_CHARS
    assert cmp_mod.render_plan_context({"id": "legacy", "task": "just a goal"}) == ""
    assert cmp_mod.render_plan_context({"id": "e", "input": {}}) == ""


def test_build_messages_mirrors_serving_goal_plus_context():
    msgs = cmp_mod.build_messages(_case("b", remaining_budget={"max_steps": 0, "max_tool_calls": 0}))
    assert msgs[0] == {"role": "system", "content": cmp_mod.SYSTEM_PROMPT}
    assert msgs[1]["content"].startswith("probe service health\nContext: ")
    assert "Remaining budget: max_steps=0" in msgs[1]["content"]
    legacy = cmp_mod.build_messages({"id": "l", "task": "plan research"})
    assert legacy[1]["content"] == "plan research"


def test_system_prompt_asks_for_catalog_capability_names():
    assert "exactly as written in the Available capabilities list" in cmp_mod.SYSTEM_PROMPT
    assert "ONLY one JSON object" in cmp_mod.SYSTEM_PROMPT  # v1 চুক্তি অক্ষত


def test_capability_check_found_missing_and_absent():
    parsed = {"strategy_key": "k", "strategy_steps": ["Run health_probe", "Summarize with summarize_doc"]}
    assert cmp_mod.capability_check({"step_capabilities_contains": ["health_probe", "summarize_doc"]}, parsed) == {
        "found": ["health_probe", "summarize_doc"], "missing": []}
    assert cmp_mod.capability_check({"step_capabilities_contains": ["health_probe", "zulu_report"]}, parsed) == {
        "found": ["health_probe"], "missing": ["zulu_report"]}
    assert cmp_mod.capability_check({"step_count_eq": 2}, parsed) is None
    assert cmp_mod.capability_check({"step_capabilities_contains": ["health_probe"]}, None) == {
        "found": [], "missing": ["health_probe"]}


def test_run_compare_keeps_legacy_tally_and_adds_capability_summary():
    cases = [
        _case("p1"),
        {"id": "b1", "task": "secret thing", "expect": {"status": "blocked", "step_count_eq": 0}},
    ]
    cases[0]["expect"] = {"status": "proposed", "step_capabilities_contains": ["health_probe", "summarize_doc"]}

    def fake(model_id, messages):
        content = messages[1]["content"]
        if "Context:" in content:  # structured input থাকা case-এ catalog অবশ্যই যাবে
            assert "Available capabilities" in content
        return '{"strategy_key": "probe", "strategy_steps": ["Run health_probe"]}'

    report = cmp_mod.run_compare(["m/x"], cases, fake)
    entry = report["models"]["m/x"]
    assert report["harness_version"] == 2
    # পুরনো grade-label tally-র নিয়ম অপরিবর্তিত: p1-এ step_count_eq নেই → ungraded;
    # b1 step_count_eq=0 কিন্তু fake steps দিয়েছে → leaked_steps (v1-এর মতোই)।
    assert entry["tally"] == {"ungraded_no_step_expectation": 1, "leaked_steps": 1}
    assert entry["capability"] == {"expected_cases": 1, "all_found": 0, "hit": 1, "miss": 1}
    assert entry["cases"][0]["capabilities"] == {"found": ["health_probe"], "missing": ["summarize_doc"]}
    assert entry["cases"][1]["capabilities"] is None


def test_prompt_mode_selects_prompt_and_is_recorded():
    # বাংলা: ন্যূনতম prompt-এ ছোট মডেল plan দেয় (নিয়ম-ভারী prompt-এ no_match collapse) —
    # দুই mode-ই অবশ্যই একই state context পাঠায়, শুধু system prompt বদলায়।
    assert cmp_mod.PLANNER_PROMPTS["strict"] == cmp_mod.SYSTEM_PROMPT
    msgs = cmp_mod.build_messages(_case("p"), cmp_mod.PLANNER_PROMPTS["minimal"])
    assert msgs[0]["content"] == cmp_mod.MINIMAL_PLANNER_PROMPT
    assert "Available capabilities" in msgs[1]["content"]
    cases = [{"id": "p1", "task": "plan research", "expect": {"step_count_eq": 1}}]
    report = cmp_mod.run_compare(
        ["m/x"], cases, lambda m, messages: '{"strategy_key": "x", "strategy_steps": ["s1"]}',
        prompt_mode="minimal")
    assert report["prompt_mode"] == "minimal"


def _gate_report(*, leaked=0, expected=15, all_found=14, hit=27, miss=3, planned=7):
    return {
        "models": {
            "m/x": {
                "tally": {"leaked_steps": leaked, "planned": planned, "blocked_ok": 8},
                "capability": {
                    "expected_cases": expected,
                    "all_found": all_found,
                    "hit": hit,
                    "miss": miss,
                },
            }
        }
    }


def test_gate_passes_at_plan_thresholds_and_picks_winner():
    # plan 2.3 acceptance: step-graded 14/15, leaked 0, capability 27/30 = 0.90 ≥ 0.80
    gate = cmp_mod.evaluate_gate(_gate_report())
    assert gate["pass"] is True
    assert gate["winner"] == "m/x"
    assert gate["models"]["m/x"]["step_graded"] == "14/15"


def test_gate_fails_closed_on_leak_below_grade_and_low_capability():
    leaked = cmp_mod.evaluate_gate(_gate_report(leaked=1))
    assert leaked["pass"] is False
    assert any("leaked_steps=1" in r for r in leaked["models"]["m/x"]["reasons"])

    short = cmp_mod.evaluate_gate(_gate_report(all_found=13))
    assert short["pass"] is False
    assert any("all_found=13" in r for r in short["models"]["m/x"]["reasons"])

    low_cap = cmp_mod.evaluate_gate(_gate_report(hit=20, miss=10))  # 0.67 < 0.80
    assert low_cap["pass"] is False
    assert any("capability ratio" in r for r in low_cap["models"]["m/x"]["reasons"])


def test_gate_rejects_incomplete_graded_set():
    # --limit runs must never pass the gate silently.
    gate = cmp_mod.evaluate_gate(_gate_report(expected=5, all_found=5, hit=9, miss=1))
    assert gate["pass"] is False
    assert any("insufficient step-graded cases" in r for r in gate["models"]["m/x"]["reasons"])


def test_gate_picks_best_passing_model_and_ignores_failures():
    report = _gate_report()
    report["models"]["m/bad"] = {
        "tally": {"leaked_steps": 2, "planned": 0, "blocked_ok": 0},
        "capability": {"expected_cases": 15, "all_found": 15, "hit": 30, "miss": 0},
    }
    report["models"]["m/better"] = {
        "tally": {"leaked_steps": 0, "planned": 9, "blocked_ok": 8},
        "capability": {"expected_cases": 15, "all_found": 15, "hit": 30, "miss": 0},
    }
    gate = cmp_mod.evaluate_gate(report)
    assert gate["pass"] is True
    assert gate["winner"] == "m/better"
    assert gate["models"]["m/bad"]["pass"] is False


def test_gate_report_mode_exit_codes(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(_gate_report()), encoding="utf-8")
    assert cmp_mod.main(["--report", str(good)]) == 0

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(_gate_report(leaked=3)), encoding="utf-8")
    assert cmp_mod.main(["--report", str(bad)]) == 1
