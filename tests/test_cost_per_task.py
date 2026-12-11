"""#1935: task identity, failed-attempt spend and durable cost projection."""

import json

import pytest

from scripts.eval import cost_per_task as cost


def test_failed_retry_spend_counts_per_logical_success():
    out = cost.aggregate(
        [
            {"task_id": "t", "status": "failed", "cost_usd": 2, "model_fallbacks": 1},
            {"task_id": "t", "status": "success", "cost_usd": 1},
        ]
    )
    assert out["total_tasks"] == out["successful_tasks"] == 1
    assert out["total_attempts"] == 2
    assert out["total_cost_usd"] == out["cost_per_successful_task_usd"] == 3
    assert out["cost_per_successful_attempt_usd"] == 1
    assert out["model_fallback_overhead_on_successes"] == 1


def test_total_spend_includes_tasks_that_never_succeeded():
    out = cost.aggregate(
        [
            {"task_id": "a", "status": "failed", "cost_usd": 2},
            {"task_id": "b", "status": "success", "cost_usd": 1},
        ]
    )
    assert out["total_tasks"] == 2
    assert out["cost_per_successful_task_usd"] == 3
    assert out["per_task"][0]["cost_usd"] == 1


def test_tenant_scoped_durable_requests_and_dedup():
    rows = [
        {
            "tenant_id": "a",
            "request_id": "r",
            "event_id": 1,
            "success": False,
            "actual_cost": 2,
        },
        {
            "tenant_id": "a",
            "request_id": "r",
            "event_id": 2,
            "success": True,
            "actual_cost": 1,
        },
        {
            "tenant_id": "b",
            "request_id": "r",
            "event_id": 1,
            "success": True,
            "actual_cost": 4,
        },
    ]
    out = cost.aggregate(rows + [rows[0]])
    assert out["total_tasks"] == out["successful_tasks"] == 2
    assert out["total_attempts"] == 3
    assert out["duplicate_attempts"] == 1
    assert out["total_cost_usd"] == 7
    assert out["cost_per_successful_task_usd"] == 3.5


def test_conflicting_duplicate_fails_instead_of_guessing():
    with pytest.raises(ValueError):
        cost.aggregate(
            [
                {"event_id": 1, "success": True, "actual_cost": 1},
                {"event_id": 1, "success": True, "actual_cost": 2},
            ]
        )


def test_actual_zero_beats_estimate_and_tokens_project():
    out = cost.aggregate(
        [
            {
                "request_id": "r",
                "success": True,
                "actual_cost": 0,
                "estimated_cost": 9,
                "input_tokens": 100,
                "output_tokens": 20,
            }
        ]
    )
    assert out["total_cost_usd"] == 0
    assert out["estimated_attempts"] == 0
    assert out["total_tokens_input"] == 100
    assert out["total_tokens_output"] == 20


def test_estimate_is_explicitly_labelled_not_measured():
    out = cost.aggregate([{"success": True, "estimated_cost": 2}])
    assert out["total_cost_usd"] == 2
    assert out["estimated_attempts"] == 1
    assert out["cost_basis"] == "estimated"


def test_unknown_cost_is_not_free_and_partial_sum_is_labelled():
    out = cost.aggregate([{"status": "success"}, {"status": "failed", "cost_usd": 2}])
    assert out["total_cost_usd"] is None
    assert out["cost_per_successful_task_usd"] is None
    assert out["known_cost_usd"] == 2
    assert out["unknown_cost_attempts"] == 1
    assert cost.task_cost({}) is None


@pytest.mark.parametrize("rows", [[], [{"status": "failed", "cost_usd": 2}]])
def test_no_success_has_undefined_cost_per_success(rows):
    out = cost.aggregate(rows)
    assert out["cost_per_successful_task_usd"] is None
    assert out["cost_per_successful_attempt_usd"] is None


def test_missing_identity_does_not_group_by_session_or_task_type():
    rows = [
        {"session_id": "s", "task_type": "chat", "status": "success", "cost_usd": 1}
    ] * 2
    assert cost.aggregate(rows)["total_tasks"] == 2
    assert cost.aggregate(rows)["total_attempts"] == 2


def test_only_explicit_incremental_tool_cost_is_added():
    assert cost.task_cost({"cost_usd": 1, "tool_calls": 10}) == 1
    assert cost.task_cost({"cost_usd": 1, "tool_cost_usd": 2}) == 3
    assert cost.task_cost({"tool_cost_usd": 2}) is None


def test_explicit_token_price_and_zero_price():
    row = {"tokens_input": 1000, "tokens_output": 1000}
    assert cost.task_cost(row, 0.5) == 1
    assert cost.task_cost(row, 0) == 0
    assert cost.task_cost(row) is None


@pytest.mark.parametrize(
    "value", [-1, True, "wrong", float("nan"), float("inf"), {}, []]
)
def test_invalid_explicit_cost_rejected(value):
    with pytest.raises(ValueError):
        cost.aggregate([{"status": "success", "actual_cost": value}])


@pytest.mark.parametrize(
    "row",
    [
        {"success": "false"},
        {"tenant_id": {}},
        {"task_id": []},
        {"tokens_input": -1},
        {"retries": 1.5},
    ],
)
def test_malformed_evidence_is_rejected(row):
    with pytest.raises(ValueError):
        cost.aggregate([{**row, "cost_usd": 1}])


def test_categorical_feedback_is_not_a_failed_attempt():
    out = cost.aggregate(
        [{"feedback": "thumbs_down", "success": None, "actual_cost": None}]
    )
    assert out["total_attempts"] == 0


def test_unknown_outcome_is_not_counted_as_failure():
    out = cost.aggregate([{"cost_usd": 1}])
    assert out["failed_tasks"] == 0
    assert out["unknown_outcome_tasks"] == 1
    assert out["success_rate"] is None


def test_legacy_tokens_and_success_counter_compatibility():
    out = cost.aggregate(
        [
            {
                "task_id": "a",
                "status": "completed",
                "cost_usd": 1,
                "tokens_input": 2,
                "tokens_output": 3,
                "tool_calls": 4,
                "retries": 1,
            }
        ]
    )
    assert out["successful_tasks"] == 1
    assert out["retry_overhead_on_successes"] == 1
    assert out["tool_call_overhead_on_successes"] == 4
    assert out["per_task"][0]["task_id"] == "a"


def test_cli_json_jsonl_and_invalid_cost(tmp_path, capsys):
    source = tmp_path / "rows.json"
    target = tmp_path / "report.json"
    source.write_text(json.dumps([{"success": True, "actual_cost": 0}]))
    assert cost.main(["-i", str(source), "-o", str(target)]) == 0
    assert json.loads(target.read_text())["total_cost_usd"] == 0
    source.write_text('{"status":"failed","cost_usd":2}\n')
    assert cost.main(["-i", str(source), "-o", str(target)]) == 0
    assert json.loads(target.read_text())["cost_per_successful_task_usd"] is None
    source.write_text('{"cost_usd":"secret-invalid-value"}')
    assert cost.main(["-i", str(source)]) == 2
    assert "secret-invalid-value" not in capsys.readouterr().err


def test_partial_tool_spend_is_not_lost_when_model_cost_unknown():
    out = cost.aggregate([{"status": "success", "tool_cost_usd": 2}])
    assert out["total_cost_usd"] is None
    assert out["known_cost_usd"] == 2


@pytest.mark.parametrize("value", [False, {}, []])
def test_malformed_counter_is_not_coerced_to_zero(value):
    with pytest.raises(ValueError):
        cost.aggregate([{"retries": value, "cost_usd": 0}])


def test_reordered_attempts_do_not_change_summary():
    rows = [
        {"task_id": "t", "status": "failed", "cost_usd": 2},
        {"task_id": "t", "status": "success", "cost_usd": 1},
    ]
    assert cost.aggregate(rows) == cost.aggregate(rows[::-1])


def test_duplicate_event_without_logical_identity_and_legacy_attempt_id():
    row = {"event_id": 7, "success": True, "actual_cost": 1}
    assert cost.aggregate([row, row])["total_attempts"] == 1
    legacy = {"attempt_id": "a", "task_id": "t", "status": "ok", "cost_usd": 1}
    assert cost.aggregate([legacy, legacy])["duplicate_attempts"] == 1


def test_legacy_task_type_and_nondict_input():
    out = cost.aggregate(
        [None, [], {"task_id": "t", "task_type": "chat", "status": "ok", "cost_usd": 1}]
    )
    assert out["per_task"][0]["task_type"] == "chat"
    assert out["total_attempts"] == 1


def test_incomplete_token_evidence_cannot_price_missing_side_as_zero():
    assert cost.task_cost({"tokens_input": 1000}, 0.5) is None
    assert cost.task_cost({"tokens_input": 1000, "tokens_output": 0}, 0.5) == 0.5


def test_numeric_overflow_and_invalid_price_fail_closed():
    with pytest.raises(ValueError):
        cost.task_cost({"cost_usd": 1e308, "tool_cost_usd": 1e308})
    with pytest.raises(ValueError):
        cost.aggregate([], float("nan"))


def test_unknown_task_outcome_makes_success_denominator_incomplete():
    out = cost.aggregate([{"status": "success", "cost_usd": 1}, {"cost_usd": 2}])
    assert out["total_cost_usd"] == 3
    assert out["unknown_outcome_tasks"] == 1
    assert out["cost_per_successful_task_usd"] is None
