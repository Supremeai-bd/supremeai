"""Cache pressure cleanup (roadmap Plan B) — offline নীতি পরীক্ষা।

লক করা গুণ: pagination (>100), threshold সীমা, closed-PR grace, reopened-PR সুরক্ষা,
deleted/inactive-branch নীতি, protected/main সুরক্ষা, অস্পষ্ট অবস্থা = skip,
নির্দিষ্ট অগ্রাধিকার-ক্রম, stop-at-target, অপর্যাপ্ত নিরাপদ ক্ষমতা, এবং
ড্রাই-রানে কোনো DELETE নয়।
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from scripts.ci.cache_pressure_policy import (
    CachePolicy,
    CacheRecord,
    classify,
    paginate_caches,
    parse_cache_record,
    select_plan,
)

NOW = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)
GIB = 1024 ** 3


def rec(cache_id=1, key="k", ref="refs/heads/feature-x", size=100, hours_ago=1.0):
    return CacheRecord(
        cache_id=cache_id,
        key=key,
        ref=ref,
        size_bytes=size,
        last_access=NOW - timedelta(hours=hours_ago),
    )


def test_parse_cache_record_valid_and_invalid():
    ok = parse_cache_record({
        "id": 7, "key": "pip-linux", "ref": "refs/heads/dev",
        "size_in_bytes": 123, "last_accessed_at": "2026-12-16T10:00:00Z",
    })
    assert ok is not None and ok.cache_id == 7 and ok.size_bytes == 123
    assert parse_cache_record({"id": 7}) is None  # key/ref নেই
    assert parse_cache_record({"id": "x", "key": "k", "ref": "r", "last_accessed_at": "2026-12-16T10:00:00Z"}) is None
    assert parse_cache_record({"id": 1, "key": "k", "ref": "r", "last_accessed_at": "not-a-date"}) is None
    assert parse_cache_record("nope") is None


def test_paginate_caches_reads_all_pages():
    page1 = {"actions_caches": [{"id": i} for i in range(100)]}
    page2 = {"actions_caches": [{"id": 100 + i} for i in range(3)]}
    pages = {1: page1, 2: page2}
    got = paginate_caches(lambda p: pages.get(p, {}))
    assert len(got) == 103  # দ্বিতীয় পেজ <100 → থামে


def test_classify_open_pr_protected_and_closed_pr_grace():
    policy = CachePolicy()
    open_state = {5: {"state": "open", "closed_at": None}}
    closed_recent = {5: {"state": "closed", "closed_at": NOW - timedelta(hours=2)}}
    closed_old = {5: {"state": "closed", "closed_at": NOW - timedelta(hours=25)}}
    pr_rec = rec(ref="refs/pull/5/merge", hours_ago=1)
    assert classify(pr_rec, pr_state=open_state, branch_state=None, now=NOW, policy=policy).decision == "protected"
    assert classify(pr_rec, pr_state=closed_recent, branch_state=None, now=NOW, policy=policy).reason == "pr_closed_within_grace"
    d = classify(pr_rec, pr_state=closed_old, branch_state=None, now=NOW, policy=policy)
    assert d.decision == "eligible" and d.reason == "closed_pr_expired"
    # অজানা PR অবস্থা = skip (fail-safe)
    assert classify(pr_rec, pr_state={}, branch_state=None, now=NOW, policy=policy).decision == "skip"


def test_classify_branch_deleted_inactive_protected():
    policy = CachePolicy()
    b = rec(ref="refs/heads/feature-x")
    deleted = {"feature-x": {"exists": False, "protected": False}}
    alive = {"feature-x": {"exists": True, "protected": False}}
    protected = {"feature-x": {"exists": True, "protected": True}}
    # deleted + grace অতিক্রান্ত
    d = classify(rec(ref="refs/heads/feature-x", hours_ago=25), branch_state=deleted, pr_state=None, now=NOW, policy=policy)
    assert d.decision == "eligible" and d.reason == "deleted_branch_expired"
    # deleted + grace এখনো নয়
    d = classify(rec(ref="refs/heads/feature-x", hours_ago=2), branch_state=deleted, pr_state=None, now=NOW, policy=policy)
    assert d.decision == "protected" and d.reason == "deleted_branch_within_grace"
    # inactive (>14 দিন) → eligible; সাম্প্রতিক → skip
    d = classify(rec(ref="refs/heads/feature-x", hours_ago=24 * 15), branch_state=alive, pr_state=None, now=NOW, policy=policy)
    assert d.decision == "eligible" and d.reason == "inactive_branch_cache"
    d = classify(b, branch_state=alive, pr_state=None, now=NOW, policy=policy)
    assert d.decision == "skip" and d.reason == "branch_recently_active"
    # API-তে protected = কখনো নয়; নাম-তালিকা (main) সবসময় সুরক্ষিত
    d = classify(rec(ref="refs/heads/feature-x", hours_ago=24 * 40), branch_state=protected, pr_state=None, now=NOW, policy=policy)
    assert d.decision == "protected" and d.reason == "protected_branch_api"
    d = classify(rec(ref="refs/heads/main", hours_ago=24 * 40), branch_state={"main": {"exists": True, "protected": False}}, pr_state=None, now=NOW, policy=policy)
    assert d.decision == "protected" and d.reason == "protected_branch_name"
    # অজানা শাখা অবস্থা = skip
    d = classify(b, branch_state={}, pr_state=None, now=NOW, policy=policy)
    assert d.decision == "skip" and d.reason == "branch_state_unknown"
    # অন্য রেফ ধরন = skip
    d = classify(rec(ref="refs/tags/v1"), branch_state=None, pr_state=None, now=NOW, policy=policy)
    assert d.decision == "skip" and d.reason == "other_ref_type"


def test_select_plan_report_only_boundary():
    policy = CachePolicy()
    decisions = [classify(rec(size=50 * GIB, hours_ago=24 * 40), pr_state=None,
                          branch_state={"feature-x": {"exists": False, "protected": False}},
                          now=NOW, policy=policy)]
    exactly = select_plan(decisions, usage_bytes=8 * GIB, policy=policy)
    assert exactly["mode"] == "report-only" and exactly["candidates"] == []
    above = select_plan(decisions, usage_bytes=8 * GIB + 1, policy=policy)
    assert above["mode"] == "cleanup" and above["candidates"]


def test_select_plan_ordering_stop_at_target_and_insufficient():
    policy = CachePolicy()
    stale_branch = {"feature-x": {"exists": False, "protected": False}}
    def mk(i: int, size: int, hrs: int):
        return classify(rec(cache_id=i, size=size, hours_ago=hrs), pr_state=None,
                        branch_state=stale_branch, now=NOW, policy=policy)

    decisions = [mk(1, 1 * GIB, 30), mk(2, 3 * GIB, 100), mk(3, 2 * GIB, 30)]
    plan = select_plan(decisions, usage_bytes=9 * GIB, policy=policy)  # need = 2 GiB
    # অগ্রাধিকার: বড় আগে → id2 (3 GiB) যথেষ্ট
    assert [d.record.cache_id for d in plan["candidates"]] == [2]
    assert plan["insufficient_safe_capacity"] is False
    # ছোট নিরাপদ ক্ষমতা: need 5 GiB কিন্তু সব মিলিয়ে 6 — ক্রম অনুযায়ী যোগ হয়
    plan2 = select_plan(decisions, usage_bytes=12 * GIB, policy=policy)  # need = 5 GiB
    assert [d.record.cache_id for d in plan2["candidates"]] == [2, 3]  # 3+2=5 GiB → stop-at-target
    # অপর্যাপ্ত: সব eligible মিলে 1 GiB, need 5 GiB
    plan3 = select_plan([mk(9, 1 * GIB, 100)], usage_bytes=12 * GIB, policy=policy)
    assert plan3["insufficient_safe_capacity"] is True


def test_dry_run_never_deletes_and_apply_rechecks(tmp_path):
    """orchestration: ড্রাই-রানে শূন্য DELETE; apply-এ re-check-ব্যর্থ হলে DELETE নয়।"""
    from scripts.ci.nightly_repo_hygiene import purge_github_actions_caches

    delete_calls: list[str] = []
    cache_pages = {
        1: {"actions_caches": [{
            "id": 42, "key": "big", "ref": "refs/heads/gone",
            "size_in_bytes": 4 * GIB, "last_accessed_at": "2026-11-01T00:00:00Z",
        }]},
    }

    def fake_http(path, method="GET"):
        if method == "DELETE":
            delete_calls.append(path)
            return 204, {}
        if path.startswith("/actions/cache/usage"):
            return 200, {"total_active_size_in_bytes": 9 * GIB}
        if path.startswith("/actions/caches?"):
            page = int(path.rsplit("page=", 1)[1])
            return 200, cache_pages.get(page, {"actions_caches": []})
        if path.startswith("/pulls?"):
            return 200, []
        if path.startswith("/branches/"):
            return 404, {}  # শাখা মুছে ফেলা
        return -1, {}

    dry = purge_github_actions_caches("o/r", "tok", dry_run=True, http_json=fake_http)
    assert dry["mode"] == "cleanup"
    assert dry["deleted_count"] == 0 and dry["reclaimed_bytes"] == 0
    assert dry["planned_delete_count"] == 1 and dry["planned_reclaim_bytes"] == 4 * GIB
    assert delete_calls == []  # ড্রাই-রানে কোনো DELETE নয়

    applied = purge_github_actions_caches("o/r", "tok", dry_run=False, http_json=fake_http)
    assert delete_calls == ["/actions/caches/42"]  # re-check পাস করে একটাই DELETE
    assert applied["deleted_count"] == 1 and applied["reclaimed_bytes"] == 4 * GIB

    # re-check ব্যর্থ (recheck তালিকায় আর নেই) → DELETE নয়
    delete_calls.clear()
    cache_pages[1] = {"actions_caches": [{
        "id": 42, "key": "big", "ref": "refs/heads/gone",
        "size_in_bytes": 4 * GIB, "last_accessed_at": "2026-11-01T00:00:00Z",
    }]}
    list_calls = {"n": 0}

    def flaky_http(path, method="GET"):
        if method == "DELETE":
            delete_calls.append(path)
            return 204, {}
        if path.startswith("/actions/caches?"):
            list_calls["n"] += 1
            # প্রথম তালিকায় আছে, recheck তালিকায় নেই
            return 200, (cache_pages.get(1) if list_calls["n"] == 1 else {"actions_caches": []})
        return fake_http(path, method)

    skipped = purge_github_actions_caches("o/r", "tok", dry_run=False, http_json=flaky_http)
    assert delete_calls == []
    assert any(s["reason"] == "recheck_failed" for s in skipped["skipped"])
    assert skipped["deleted_count"] == 0
