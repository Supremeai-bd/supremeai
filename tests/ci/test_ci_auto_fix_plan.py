from scripts.ci.ci_auto_fix_plan import plan_for
from scripts.ci.ci_failure_classifier import Classification


def test_stall_allows_one_rerun():
    plan = plan_for(Classification("rerun_once", "stall_budget_guard", "high"), run_attempt=1)
    assert plan.allowed is True
    assert plan.action == "rerun_failed_jobs"


def test_second_attempt_not_allowed():
    plan = plan_for(Classification("rerun_once", "stall_budget_guard", "high"), run_attempt=2)
    assert plan.allowed is False


def test_unknown_not_allowed():
    plan = plan_for(Classification("no_action", "unknown_failure", "low"), run_attempt=1)
    assert plan.allowed is False
