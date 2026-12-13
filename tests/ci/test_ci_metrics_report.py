import json

from scripts.ci.ci_metrics_report import compute_pr_metrics


def test_ttfg_and_reruns():
    m = compute_pr_metrics(
        pr_number=10,
        pr_created_at="2026-12-13T00:00:00Z",
        merged_at="2026-12-13T01:00:00Z",
        runs=[
            {"status": "completed", "conclusion": "failure", "created_at": "2026-12-13T00:05:00Z", "updated_at": "2026-12-13T00:10:00Z"},
            {"status": "completed", "conclusion": "success", "created_at": "2026-12-13T00:20:00Z", "updated_at": "2026-12-13T00:30:00Z", "actions_minutes": 12.5},
            {"status": "completed", "conclusion": "success", "created_at": "2026-12-13T00:40:00Z", "updated_at": "2026-12-13T00:45:00Z", "held_not_verified": True, "actions_minutes": 0.2},
        ],
    )
    assert m.run_count == 3
    assert m.reruns_per_merge == 2
    assert m.first_green_at == "2026-12-13T00:30:00Z"
    assert m.time_to_first_green_seconds == 1800
    assert m.false_green_held_runs == 1
    assert m.actions_minutes == 12.7


def test_no_green():
    m = compute_pr_metrics(pr_number=1, pr_created_at="2026-12-13T00:00:00Z", merged_at=None, runs=[])
    d = m.as_dict()
    assert d["first_green_at"] is None
    assert d["time_to_first_green_seconds"] is None
    assert d["reruns_per_merge"] == 0
