from scripts.ci.ci_failure_classifier import classify_failure_text


def test_stall_is_rerun_once():
    c = classify_failure_text("budget-guard: 150s ধরে কোনো টেস্ট-অগ্রগতি নেই (stall)")
    assert c.kind == "rerun_once"
    assert c.reason == "stall_budget_guard"


def test_real_test_failure_is_not_rerun():
    c = classify_failure_text("FAILED tests/ci/test_x.py::test_y - AssertionError")
    assert c.kind == "no_action"


def test_unknown_is_fail_closed():
    c = classify_failure_text("something weird happened")
    assert c.kind == "no_action"
    assert c.reason == "unknown_failure"


def test_empty_is_fail_closed():
    assert classify_failure_text("").kind == "no_action"
