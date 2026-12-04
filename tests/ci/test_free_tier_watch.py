"""Tests for scripts/monitoring/free_tier_watch.py (two-axis free-tier report).

বাংলা মন্তব্য: নেটওয়ার্ক ছাড়াই (fake transport) LIMIT ও UNUSED দুই অক্ষ যাচাই।
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("free_tier_watch", ROOT / "scripts/monitoring/free_tier_watch.py")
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


def test_parse_wrangler_reads_crons_and_account():
    info = ftw.parse_wrangler('name = "x"\naccount_id = "abc"\n[triggers]\ncrons = ["*/10 * * * *", "0 * * * *"]\n')
    assert info == {"name": "x", "account": "abc", "crons": ["*/10 * * * *", "0 * * * *"]}
    assert ftw.parse_wrangler('name = "y"\n')["crons"] == []


def test_static_cron_count_per_account(policy):
    files = ftw.tracked_files(ROOT)
    rows = ftw.static_cron_findings(policy, ROOT, files)
    primary = [r for r in rows if r["scope"] == "cloudflare:primary"]
    assert len(primary) == 1
    # #1506 B5: keep-warm/kaggle সরানো ও studio-র বাড়তি */10 বাদ — primary-তে ১টি cron।
    assert primary[0]["used"] == 1
    assert primary[0]["source"] == "static"


def test_service_registry_parser_reads_render_services():
    services = ftw.parse_service_registry((ROOT / "config/service_registry.yaml").read_text(encoding="utf-8"))
    assert services["api"]["platform"] == "render"
    assert services["api"]["canonical_api_key_env"] == "RENDER_API_KEY_5"
    assert services["api"]["production_url"].startswith("https://")


def test_render_projection_counts_keepwarm_targets(policy):
    rows = ftw.static_render_findings(policy, ROOT, NOW)
    api = next(r for r in rows if r["scope"] == "render:api")
    # ডিসেম্বর = ৩১ দিন = ৭৪৪ ঘণ্টা; keep-warm সেবাটিকে ২৪/৭ জাগিয়ে রাখে।
    assert api["used"] == 744
    # একটা সেবা সারা মাস চালু থাকলে ৭৪৪ঘ ≤ ৭৫০ঘ — free tier-এ নকশা অনুযায়ীই চলে, তাই OK (owner, 2026-12-04)।
    assert api["level"] == "OK"
    assert all(r["level"] == "OK" for r in rows)  # প্রতিটা workspace-এ ১টা always-on সেবা


@pytest.mark.parametrize(("always_on", "sleep_capable", "level"), [
    (0, 0, "OK"), (0, 3, "OK"),   # কেউ জেগে নেই
    (1, 0, "OK"),                 # ১টা ২৪/৭ = ৭৪৪ঘ, ৭৫০ঘ-এর মধ্যে
    (1, 1, "WARN"),               # বাকি সেবার জন্য মাত্র ~৬ঘ থাকে
    (2, 0, "CRIT"), (3, 1, "CRIT"),  # ১-এর বেশি always-on = ১৪৮৮ঘ+ > ৭৫০ঘ
])
def test_render_hours_rule_more_than_one_always_on_warns(policy, always_on, sleep_capable, level):
    assert ftw.render_hours_level(always_on, sleep_capable, policy) == level


def test_unused_scan_detects_presence_and_absence(policy, tmp_path):
    (tmp_path / "wrangler.toml").write_text('name = "w"\n[[kv_namespaces]]\nbinding = "K"\n')
    rows = ftw.scan_unused(policy, tmp_path, ["wrangler.toml"])
    ids = {r["id"] for r in rows}
    assert "cloudflare.kv" not in ids
    assert {"cloudflare.d1", "cloudflare.queues", "cloudflare.r2"} <= ids
    assert all(r["axis"] == "UNUSED" and r["benefit"] for r in rows)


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
    assert all("boom" in r["detail"] for r in primary)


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
    assert "RENDER_API" not in hours["scope"]
    minutes = next(r for r in rows if r["id"] == "render.pipeline_minutes_month")
    assert minutes["used"] == 12.0  # শুধু এই মাসের deploy (২ সেবা × ৬ মিনিট)


def test_live_supabase_without_url_is_unknown(policy):
    rows = ftw.live_supabase(policy, {})
    assert rows[0]["level"] == "UNKNOWN"


def test_live_supabase_uses_psql(policy):
    rows = ftw.live_supabase(policy, {"DB_SCHEMA_CHECK_URL": "postgres://x"},
                             psql=lambda url, sql: 27 * 1024 * 1024 if "pg_database_size" in sql else 0)
    db = next(r for r in rows if r["id"] == "supabase.db_size_mb")
    assert db["used"] == 27.0 and db["level"] == "OK"


def test_merge_prefers_measured_live_value(policy):
    static = [ftw.limit_finding(policy, "cloudflare.cron_triggers_account", "cloudflare:primary", 4, "static")]
    live = [ftw.limit_finding(policy, "cloudflare.cron_triggers_account", "cloudflare:primary", 3, "live")]
    merged = ftw.merge_limits(static, live)
    assert [r["source"] for r in merged] == ["live"]
    unknown = [ftw.unknown_finding(policy, "cloudflare.cron_triggers_account", "cloudflare:primary", "x")]
    assert {r["source"] for r in ftw.merge_limits(static, unknown)} == {"static", "live"}


def test_report_markdown_and_annotations(policy):
    report = ftw.build_report(policy, ROOT, NOW, live=False, env={})
    md = ftw.to_markdown(report)
    assert "### 1. Limits" in md and "### 2. Unused" in md and "### 3. Not measured" in md
    notes = ftw.annotations(report)
    assert all(n.startswith("::warning ") for n in notes)
    assert any("Unused free-tier benefits" in n for n in notes)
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
