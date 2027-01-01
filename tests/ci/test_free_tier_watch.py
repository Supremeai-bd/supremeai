"""Offline tests for ops/monitoring/free_tier_watch.py limits and evidence reporting.

বাংলা মন্তব্য: fake transport দিয়ে LIMIT ও repository FEATURE evidence যাচাই।
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("free_tier_watch", ROOT / "ops/monitoring/free_tier_watch.py")
ftw = importlib.util.module_from_spec(SPEC)
sys.modules["free_tier_watch"] = ftw
SPEC.loader.exec_module(ftw)

NOW = dt.datetime(2026, 12, 3, 21, 0, tzinfo=dt.timezone.utc)


@pytest.fixture()
def policy():
    return ftw.load_policy()


def test_policy_limits_carry_official_sources(policy):
    for limit_id, spec in policy["limits"].items():
        assert spec["limit"] > 0, limit_id
        assert spec["source"].startswith("https://"), limit_id
        assert spec["on_exceed"], limit_id
    assert policy["thresholds"] == {"warn_pct": 70, "crit_pct": 90}


@pytest.mark.parametrize(("pct", "level"), [(None, "UNKNOWN"), (10, "OK"), (70, "WARN"), (89.9, "WARN"), (90, "CRIT"), (120, "CRIT")])
def test_level_thresholds(policy, pct, level):
    assert ftw.level_for(pct, policy["thresholds"]) == level


def test_lower_bound_below_warning_is_not_reported_as_safe(policy):
    partial = ftw.limit_finding(policy, "cloudflare.workers_per_account", "cloudflare:primary", 5,
                                "lower_bound", "listing capped")
    crossing = ftw.limit_finding(policy, "cloudflare.workers_per_account", "cloudflare:primary", 70,
                                 "lower_bound", "listing capped")
    assert partial["level"] == "UNKNOWN"
    assert crossing["level"] == "WARN"


def test_parse_wrangler_reads_crons_and_account():
    info = ftw.parse_wrangler('name = "x"\naccount_id = "abc"\n[triggers]\ncrons = ["*/10 * * * *", "0 * * * *"]\n')
    assert info == {"name": "x", "account": "abc", "crons": ["*/10 * * * *", "0 * * * *"]}
    assert ftw.parse_wrangler('name = "y"\n')["crons"] == []


def test_static_cron_count_per_account(policy):
    files = ftw.tracked_files(ROOT)
    rows = ftw.static_cron_findings(policy, ROOT, files)
    by_scope = {r["scope"]: r for r in rows}
    # The primary account still declares one core-edge cron and one studio cron.
    # Keep-warm/Kaggle are assigned to secondary; core-edge's replica is tertiary.
    assert {scope: row["used"] for scope, row in by_scope.items()} == {
        "cloudflare:primary": 2,
        "cloudflare:secondary": 2,
        "cloudflare:tertiary": 1,
    }
    primary = by_scope["cloudflare:primary"]
    assert "supremeai-core-edge" in primary["detail"]
    assert "supremeai-studio" in primary["detail"]
    assert primary["source"] == "static"


def test_service_registry_parser_reads_render_services():
    services = ftw.parse_service_registry((ROOT / "config/service_registry.yaml").read_text(encoding="utf-8"))
    assert services["api_blue"]["platform"] == "render"
    assert services["api_blue"]["canonical_api_key_env"] == "RENDER_API_KEY_5"
    assert services["api_blue"]["production_url"].startswith("https://")


def test_render_projection_counts_keepwarm_targets(policy):
    rows = ftw.static_render_findings(policy, ROOT, NOW)
    api = next(r for r in rows if r["scope"] == "render:api_blue")
    # ডিসেম্বর = ৩১ দিন = ৭৪৪ ঘণ্টা; keep-warm সেবাটিকে ২৪/৭ জাগিয়ে রাখে।
    assert api["used"] == 744
    assert api["scope_key"] == "render:key#4"
    # একটা সেবা সারা মাস চালু থাকলে ৭৪৪ঘ ≤ ৭৫০ঘ — free tier-এ নকশা অনুযায়ীই চলে, তাই OK (owner, 2026-12-04)।
    assert api["level"] == "OK"
    assert all(r["level"] in {"OK", "WARN"} for r in rows)  # কোনো workspace-এ CRIT নেই (api_green+browser শেয়ার্ড)


@pytest.mark.parametrize(("always_on", "sleep_capable", "level"), [
    (0, 0, "OK"), (0, 3, "OK"),   # কেউ জেগে নেই
    (1, 0, "OK"),                 # ১টা ২৪/৭ = ৭৪৪ঘ, ৭৫০ঘ-এর মধ্যে
    (1, 1, "WARN"),               # বাকি সেবার জন্য মাত্র ~৬ঘ থাকে
    (2, 0, "CRIT"), (3, 1, "CRIT"),  # ১-এর বেশি always-on = ১৪৮৮ঘ+ > ৭৫০ঘ
])
def test_render_hours_rule_more_than_one_always_on_warns(policy, always_on, sleep_capable, level):
    assert ftw.render_hours_level(always_on, sleep_capable, policy) == level


def test_feature_scan_separates_code_presence_from_live_use(policy, tmp_path):
    (tmp_path / "wrangler.toml").write_text('name = "w"\n[[kv_namespaces]]\nbinding = "K"\n')
    features = ftw.scan_features(policy, tmp_path, ["wrangler.toml"])
    by_id = {row["id"]: row for row in features}
    assert by_id["cloudflare.kv"]["status"] == "CODE_REFERENCE_FOUND"
    assert by_id["cloudflare.kv"]["detail"].startswith("Text match")
    assert by_id["cloudflare.d1"]["status"] == "NO_REPOSITORY_REFERENCE"
    assert "live use are unverified" in by_id["cloudflare.d1"]["detail"]
    assert all(row["axis"] == "FEATURE" and row["benefit"] for row in features)
    assert "cloudflare.kv" not in {row["id"] for row in ftw.scan_unused(policy, tmp_path, ["wrangler.toml"])}


def test_idle_accounts_follow_placement_and_workflows(policy, tmp_path):
    wf = tmp_path / ".github/workflows"
    wf.mkdir(parents=True)
    (wf / "d.yml").write_text("env:\n  A: ${{ secrets.CLOUDFLARE_QUATERNARY_ACCOUNT_ID }}\n")
    rows = ftw.static_idle_accounts(policy, tmp_path, [".github/workflows/d.yml"])
    ids = {r["id"] for r in rows}
    # secondary (keep-warm, kaggle) ও tertiary (core-edge replica) placement-এ আছে।
    assert "cloudflare.account.secondary" not in ids
    assert "cloudflare.account.tertiary" not in ids
    assert "cloudflare.account.quaternary" not in ids  # workflow reference
    assert "cloudflare.account.quinary" in ids


def test_static_crons_follow_placement(policy):
    rows = {r["scope"]: r for r in ftw.static_cron_findings(policy, ROOT, ftw.tracked_files(ROOT))}
    assert "supremeai-render-keepwarm" in rows["cloudflare:secondary"]["detail"]
    assert "supremeai-render-keepwarm" not in rows["cloudflare:primary"]["detail"]


class FakeTransport:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url))
        for needle, value in self.routes:
            if needle in url:
                if isinstance(value, Exception):
                    raise value
                return value
        raise AssertionError(f"unexpected call {method} {url}")


def test_live_cloudflare_measures_and_flags_idle_account(policy):
    env = {"CLOUDFLARE_ACCOUNT_ID": "a1", "CLOUDFLARE_API_TOKEN": "t",
           "CLOUDFLARE_SECONDARY_ACCOUNT_ID": "a2", "CLOUDFLARE_SECONDARY_EMAIL": "e",
           "CLOUDFLARE_SECONDARY_GLOBAL_API_KEY": "k"}
    graphql = {"data": {"viewer": {"accounts": [{
        "w": [{"sum": {"requests": 80000}}],
        "kv": [{"sum": {"requests": 10}, "dimensions": {"actionType": "read"}},
               {"sum": {"requests": 950}, "dimensions": {"actionType": "write"}}]}]}}}
    transport = FakeTransport([
        ("/accounts/a1/workers/scripts/w1/schedules", {"success": True, "result": {"schedules": [{"cron": "*/10 * * * *"}]}}),
        ("/accounts/a1/workers/scripts", {"success": True, "result": [{"id": "w1"}]}),
        ("/accounts/a2/workers/scripts", {"success": True, "result": []}),
        ("/graphql", graphql),
        ("/pages/projects", {"success": True, "result": []}),
    ])
    limits, unused = ftw.live_cloudflare(policy, env, transport, NOW)
    by = {(r["id"], r["scope"]): r for r in limits}
    assert by[("cloudflare.workers_requests_day", "cloudflare:primary")]["level"] == "WARN"
    assert by[("cloudflare.kv_writes_day", "cloudflare:primary")]["level"] == "CRIT"
    assert by[("cloudflare.cron_triggers_account", "cloudflare:primary")]["used"] == 1
    assert by[("cloudflare.workers_requests_day", "cloudflare:tertiary")]["level"] == "UNKNOWN"
    assert [u["id"] for u in unused] == ["cloudflare.account.secondary"]


def test_live_cloudflare_failure_is_unknown_not_zero(policy):
    env = {"CLOUDFLARE_ACCOUNT_ID": "a1", "CLOUDFLARE_API_TOKEN": "t"}
    transport = FakeTransport([("api.cloudflare.com", RuntimeError("boom"))])
    limits, _ = ftw.live_cloudflare(policy, env, transport, NOW)
    primary = [r for r in limits if r["scope"] == "cloudflare:primary"]
    assert primary and all(r["level"] == "UNKNOWN" and r["used"] is None for r in primary)
    assert all("RuntimeError" in r["detail"] for r in primary)


def test_live_cloudflare_missing_credentials_reports_each_metric(policy):
    limits, _ = ftw.live_cloudflare(policy, {}, FakeTransport([]), NOW)
    expected = {
        "cloudflare.workers_per_account", "cloudflare.cron_triggers_account",
        "cloudflare.workers_requests_day", "cloudflare.kv_reads_day",
        "cloudflare.kv_writes_day", "cloudflare.pages_builds_month",
    }
    assert len(limits) == len(policy["cloudflare"]["accounts"]) * len(expected)
    assert {row["id"] for row in limits} == expected
    assert all(row["level"] == "UNKNOWN" and row["source"] == "unknown" for row in limits)


def test_cf_list_marks_page_budget_cap_incomplete():
    class PagedCloudflare:
        def __call__(self, method, url, headers, body):
            page = int(url.split("page=")[1].split("&")[0])
            return {"success": True,
                    "result": [{"id": f"item-{page}-1"}, {"id": f"item-{page}-2"}],
                    "result_info": {"total_pages": 3}}

    rows, complete = ftw._cf_list_all(PagedCloudflare(), {}, "/accounts/a/workers/scripts",
                                       page_size=2, max_pages=2)
    assert len(rows) == 4
    assert complete is False


def test_live_render_groups_by_workspace(policy):
    svc = lambda sid, url: {"service": {"id": sid, "name": sid, "ownerId": "own-1", "suspended": "not_suspended",
                                         "serviceDetails": {"plan": "free", "url": url}}}
    services = [svc("s1", "https://supremeai-api-ulw0.onrender.com"),
                svc("s2", "https://supremeai-primary-node-5xso.onrender.com")]
    deploys = [{"deploy": {"createdAt": "2026-12-02T10:00:00Z", "finishedAt": "2026-12-02T10:06:00Z"}},
               {"deploy": {"createdAt": "2026-11-20T10:00:00Z", "finishedAt": "2026-11-20T10:30:00Z"}}]
    transport = FakeTransport([("/deploys", deploys), ("/services?limit=100", services)])
    env = {"RENDER_API_KEY_1": "k1", "RENDER_API_KEY_5": "k5"}
    rows = ftw.live_render(policy, env, transport, NOW, ROOT)
    hours = next(r for r in rows if r["id"] == "render.instance_hours_workspace_month")
    # একই workspace-এ দুইটি ২৪/৭ সেবা = ১৪৮৮ঘ > ৭৫০ঘ → সব free সেবা suspend হওয়ার ঝুঁকি।
    assert hours["used"] == 1488 and hours["level"] == "CRIT"
    assert "key#1/key#4" in hours["scope"]  # positions in policy render.api_key_envs
    assert hours["covers_scopes"] == ["render:key#1", "render:key#4"]
    assert "RENDER_API" not in hours["scope"]
    minutes = next(r for r in rows if r["id"] == "render.pipeline_minutes_month")
    assert minutes["used"] == 12.0  # শুধু এই মাসের deploy (২ সেবা × ৬ মিনিট)


def test_render_missing_keys_report_both_metrics_per_key(policy):
    rows = ftw.live_render(policy, {}, FakeTransport([]), NOW, ROOT)
    ids = {"render.instance_hours_workspace_month", "render.pipeline_minutes_month"}
    assert len(rows) == len(policy["render"]["api_key_envs"]) * len(ids)
    assert {row["id"] for row in rows} == ids
    assert all(row["level"] == "UNKNOWN" and row["source"] == "unknown" for row in rows)
    assert {row["scope"] for row in rows} == {
        f"render:key#{position}" for position in range(1, len(policy["render"]["api_key_envs"]) + 1)
    }


def test_render_full_page_is_not_treated_as_complete():
    full_page = [{"service": {"id": f"s-{n}"}} for n in range(2)]
    transport = FakeTransport([("/services?limit=2", full_page)])
    rows, complete = ftw._render_list_page(transport, "/services", {}, page_size=2)
    assert rows == full_page
    assert complete is False
    assert "after=" not in transport.calls[0][1]


def test_render_incomplete_inventory_does_not_report_a_safe_zero(policy):
    page = [{"service": {"id": "s1", "ownerId": "owner-1",
                         "serviceDetails": {"plan": "free", "url": "https://sleep.onrender.com"}}}]
    page.extend({} for _ in range(99))
    transport = FakeTransport([("/deploys?limit=100", []), ("/services?limit=100", page)])
    rows = ftw.live_render(policy, {"RENDER_API_KEY_1": "key"}, transport, NOW, ROOT)
    hours = next(row for row in rows if row["id"] == "render.instance_hours_workspace_month")
    assert hours["source"] == "lower_bound"
    assert hours["level"] == "UNKNOWN"
    assert "100-item page cap" in hours["detail"]


def test_live_supabase_without_url_reports_database_and_storage_unknown(policy):
    rows = ftw.live_supabase(policy, {})
    assert {row["id"] for row in rows} == {"supabase.db_size_mb", "supabase.storage_mb"}
    assert all(row["level"] == "UNKNOWN" and row["source"] == "unknown" for row in rows)


def test_live_supabase_uses_psql(policy):
    rows = ftw.live_supabase(policy, {"DB_SCHEMA_CHECK_URL": "postgres://x"},
                             psql=lambda url, sql: 27 * 1024 * 1024 if "pg_database_size" in sql else 0)
    db = next(r for r in rows if r["id"] == "supabase.db_size_mb")
    assert db["used"] == 27.0 and db["level"] == "OK"


def test_merge_replaces_only_measured_matching_scope(policy):
    primary = ftw.limit_finding(policy, "cloudflare.cron_triggers_account", "cloudflare:primary", 4, "static")
    tertiary = ftw.limit_finding(policy, "cloudflare.cron_triggers_account", "cloudflare:tertiary", 1, "static")
    measured_primary = ftw.limit_finding(policy, "cloudflare.cron_triggers_account", "cloudflare:primary", 3, "live")
    merged = ftw.merge_limits([primary, tertiary], [measured_primary])
    assert {(row["scope"], row["source"]) for row in merged} == {
        ("cloudflare:primary", "live"), ("cloudflare:tertiary", "static")
    }

    unknown = ftw.unknown_finding(policy, "cloudflare.cron_triggers_account", "cloudflare:primary", "x")
    merged_unknown = ftw.merge_limits([primary], [unknown])
    assert {(row["scope"], row["source"]) for row in merged_unknown} == {
        ("cloudflare:primary", "static"), ("cloudflare:primary", "unknown")
    }


def test_merge_can_match_explicit_render_scope_alias(policy):
    static = ftw.limit_finding(
        policy, "render.instance_hours_workspace_month", "render:api", 744, "static",
        scope_key="render:key#4",
    )
    live = ftw.limit_finding(
        policy, "render.instance_hours_workspace_month", "render:owner-1 (key#1/key#4)", 744, "estimate",
        scope_key="render:workspace:owner-1", covers_scopes=("render:key#1", "render:key#4"),
    )
    assert ftw.merge_limits([static], [live]) == [live]


def test_report_markdown_and_annotations(policy):
    report = ftw.build_report(policy, ROOT, NOW, live=False, env={})
    md = ftw.to_markdown(report)
    assert "### 1. Limits" in md and "### 2. Repository feature evidence" in md and "### 3. Not measured" in md
    assert "not a live-use inventory" in md
    assert "No match does not prove the provider feature is unused" in md
    assert "render.provider_usage_counters" in md
    notes = ftw.annotations(report)
    assert all(n.startswith("::warning ") for n in notes)
    assert any("Unverified free-tier opportunities" in n for n in notes)
    json.dumps(report, default=str)


def test_notify_only_on_change_or_weekly(policy):
    report = {"limits": [ftw.limit_finding(policy, "supabase.db_size_mb", "supabase", 480, "live")], "unused": []}
    fp = ftw.alert_fingerprint(report)
    assert ftw.should_notify(report, {}, NOW)
    assert not ftw.should_notify(report, {"fingerprint": fp, "notified_at": NOW.isoformat()}, NOW)
    old = (NOW - dt.timedelta(days=8)).isoformat()
    assert ftw.should_notify(report, {"fingerprint": fp, "notified_at": old}, NOW)
    calm = {"limits": [ftw.limit_finding(policy, "supabase.db_size_mb", "supabase", 10, "live")], "unused": []}
    assert not ftw.should_notify(calm, {}, NOW)


def test_telegram_skips_cleanly_without_credentials():
    assert ftw.send_telegram("x", {}, FakeTransport([])) is False


def test_strict_exit_code(monkeypatch):
    monkeypatch.setattr(ftw, "build_report", lambda *a, **k: {
        "generated_at": "t", "mode": "static", "verified_on": "d", "thresholds": {"warn_pct": 70, "crit_pct": 90},
        "limits": [{"level": "CRIT", "id": "x", "scope": "s", "used": 1, "limit": 1, "unit": "u", "pct": 100,
                    "source": "static", "detail": "", "on_exceed": "e", "reference": "https://x"}],
        "unused": [], "blind_spots": []})
    assert ftw.main([]) == 0
    assert ftw.main(["--strict"]) == 2


# ── V.16/V.16b: GitHub Actions estimate, ledger, critical issue, banner ─────


def _run_row(created: str, updated: str, status: str = "completed") -> dict:
    return {"status": status, "created_at": created, "updated_at": updated}


def test_live_github_actions_estimates_minutes(policy):
    def fake_transport(method, url, headers, body):
        assert "/actions/runs" in url
        return {"workflow_runs": [
            _run_row("2026-12-20T00:00:00Z", "2026-12-20T00:10:00Z"),
            _run_row("2026-12-20T01:00:00Z", "2026-12-20T01:30:00Z"),
            _run_row("2026-12-20T02:00:00Z", "2026-12-20T02:05:00Z", status="in_progress"),
        ]}

    findings = ftw.live_github_actions(policy, {"GITHUB_TOKEN": "t"}, fake_transport, NOW)
    by_scope = {f["scope"]: f for f in findings}
    row = by_scope["github:Supremeai-bd/supremeai"]
    assert row["used"] == 40.0
    assert row["level"] == "OK"
    assert "Estimate" in row["detail"]


def test_live_github_actions_unknown_on_transport_failure(policy):
    def boom(method, url, headers, body):
        raise RuntimeError("HTTP 403")

    findings = ftw.live_github_actions(policy, {}, boom, NOW)
    assert findings and all(f["level"] == "UNKNOWN" for f in findings)


def test_write_ledger_ddl_and_insert(policy):
    calls: list[tuple[str, str]] = []
    report = {"generated_at": "2026-12-03T21:00:00Z", "limits": [
        ftw.limit_finding(policy, "supabase.db_size_mb", "supabase", 100.0, "live"),
    ]}
    written = ftw.write_ledger(report, policy, {"DB_SCHEMA_CHECK_URL": "postgres://x"},
                                psql_exec=lambda url, sql: calls.append((url, sql)))
    assert written == 1
    assert "CREATE TABLE IF NOT EXISTS free_tier_ledger" in calls[0][1]
    assert "INSERT INTO free_tier_ledger" in calls[1][1]
    assert "supabase.db_size_mb" in calls[1][1]


def test_write_ledger_requires_db_url(policy):
    with pytest.raises(RuntimeError):
        ftw.write_ledger({"limits": []}, policy, {}, psql_exec=lambda url, sql: None)


def test_critical_issue_create_update_clear(policy):
    crit = ftw.limit_finding(policy, "supabase.db_size_mb", "supabase", 999999.0, "live")
    assert crit["level"] == "CRIT"
    calls: list[tuple[str, str]] = []

    def transport(method, url, headers, body):
        calls.append((method, url))
        if "/search/issues" in url:
            return {"items": []}
        return {"number": 77}

    out = ftw.upsert_critical_issue({"generated_at": "t", "limits": [crit]},
                                    {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r"}, transport)
    assert out == "created:#77"
    assert ("POST", "https://api.github.com/repos/o/r/issues") in calls

    def transport_existing(method, url, headers, body):
        calls.append((method, url))
        if "/search/issues" in url:
            return {"items": [{"number": 77, "body": "old"}]}
        return {}

    out2 = ftw.upsert_critical_issue({"generated_at": "t", "limits": []},
                                     {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r"}, transport_existing)
    assert out2 == "cleared:#77"
    assert ftw.upsert_critical_issue({"limits": []}, {}, transport) == "skipped:no-token"


def test_banner_markdown_warn_and_clear(policy):
    ok_report = {"limits": [ftw.limit_finding(policy, "supabase.db_size_mb", "supabase", 1.0, "live")]}
    assert "No free-tier warnings" in ftw.banner_markdown(ok_report)
    crit = ftw.limit_finding(policy, "supabase.db_size_mb", "supabase", 999999.0, "live")
    flagged = ftw.banner_markdown({"limits": [crit]})
    assert "CRIT" in flagged and "supabase.db_size_mb" in flagged
