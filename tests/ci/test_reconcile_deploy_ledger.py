"""Deploy Reconciliation (issue #2342) — বিশুদ্ধ সিদ্ধান্ত-ফাংশনের offline টেস্ট।

লক করা গুণ:
  * match_watch — plan_render_deploys-এর মিল নীতি (watch/exclude/TOPOLOGY_FILES)
  * decide_service — in-sync / missed / no-deploy-yet / in-progress / unknown
  * লুপ-গার্ড — building ডিপ্লয় থাকলে নতুন force-deploy নয় (in-progress → apply স্কিপ)
  * deploy_record/deploy_commit — Render payload পার্সিং (ledger SHA উৎস)
"""

from __future__ import annotations

from ops.ci import reconcile_deploy_ledger as ledger
from ops.ci.plan_render_deploys import TOPOLOGY_FILES
from ops.ci.render_trigger_deploy import deploy_commit, deploy_record


SPEC = {
    "core": {
        "watch_paths": ["core/**", "gateway/**"],
        "exclude_paths": ["gateway/tests/**"],
    },
    "mcp": {
        "watch_paths": ["mcp/**"],
    },
}


def test_match_watch_respects_watch_and_exclude():
    assert ledger.match_watch(SPEC["core"], "core/main.py")
    assert ledger.match_watch(SPEC["core"], "gateway/routes.py")
    assert not ledger.match_watch(SPEC["core"], "gateway/tests/test_x.py")  # exclude
    assert not ledger.match_watch(SPEC["core"], "docs/README.md")


def test_match_watch_topology_file_changes_trigger_every_service():
    sample = sorted(TOPOLOGY_FILES)[0]
    assert ledger.match_watch(SPEC["core"], sample)
    assert ledger.match_watch(SPEC["mcp"], sample)


def test_decide_service_in_sync_when_no_touching_commits():
    window = [("a" * 40, ["docs/README.md"])]
    status, touching = ledger.decide_service(SPEC["core"], {"status": "live"}, window)
    assert status == "in-sync"
    assert touching == []


def test_decide_service_missed_lists_touching_shas_newest_last():
    window = [("a" * 40, ["core/x.py"]), ("b" * 40, ["docs/README.md"]), ("c" * 40, ["gateway/y.py"])]
    status, touching = ledger.decide_service(SPEC["core"], {"status": "live"}, window)
    assert status == "missed"
    assert touching == ["a" * 40, "c" * 40]


def test_decide_service_no_deploy_yet():
    status, touching = ledger.decide_service(SPEC["mcp"], {}, [("a" * 40, ["mcp/x.ts"])])
    assert status == "no-deploy-yet"
    assert touching == ["a" * 40]


def test_loop_guard_in_progress_skips_redeploy():
    window = [("a" * 40, ["core/x.py"])]
    status, touching = ledger.decide_service(
        SPEC["core"], {"status": "build_in_progress", "commit": {"id": "z" * 40}}, window
    )
    assert status == "in-progress"
    assert touching == []  # apply-এর তালিকায় যাবে না


def test_deploy_record_and_commit_parse_render_payloads():
    payload = {"deploy": {"id": "d-1", "status": "live", "commit": {"id": "f" * 40}}}
    record = deploy_record(payload)
    assert record["id"] == "d-1"
    assert deploy_commit(record) == "f" * 40
    assert deploy_commit({"commitId": "e" * 40}) == "e" * 40
    assert deploy_commit({"status": "live"}) is None
    assert deploy_record("not-a-dict") == {}


def test_excluded_services_never_in_targets():
    assert "ci_runner" in ledger.EXCLUDED_SERVICES
    assert "ci-runner" in ledger.EXCLUDED_SERVICES


# ---------------------------------------------------------------------------
# রিভিউ-ফিক্স টেস্ট: wrong-service fallback বন্ধ, live-স্ট্যাটাস ফিল্টার,
# no_commit/bad_sha reachable, loop-guard-এ pre_deploy_in_progress।
# ---------------------------------------------------------------------------


def test_pre_deploy_in_progress_is_a_loop_guard_state():
    # Render-এর pre-deploy migration চলাকালীন ভুল "missed" নয় — লুপ-গার্ড।
    assert "pre_deploy_in_progress" in ledger.IN_PROGRESS_STATES


class _FakeClient:
    """list_deploys-ই যা দেয় — reconcile-এর API পাথ অফলাইনে যাচাইয়ের জন্য।"""

    def __init__(self, records):
        self._records = records
        self.calls: list[tuple[str, int]] = []

    def list_deploys(self, service_id="", limit=5):
        self.calls.append((service_id, limit))
        return self._records


class _FakeApiErrorClient:
    """list_deploys-এ RenderApiError রেইজ করে — stale-service (404) পাথ যাচাইয়ের জন্য।"""

    def __init__(self, status: int, message: str = "Render API GET /services/x/deploys failed: HTTP 404"):
        self._status = status
        self._message = message

    def list_deploys(self, service_id="", limit=5):
        raise ledger.RenderApiError(self._message, status=self._status)


def _core_spec_env(service_id):
    """রেজিস্ট্রি spec-এ core-এর env মান বসানো সহজ করার হেল্পার।"""
    return {
        "core": {
            "watch_paths": ["core/**"],
            "canonical_service_id_env": "RENDER_TEST_CORE_SERVICE_ID",
            "_service_id": service_id,
        }
    }


def test_service_id_validation_rejects_empty_and_malformed(monkeypatch):
    spec = {"canonical_service_id_env": "RENDER_TEST_CORE_SERVICE_ID", "watch_paths": ["core/**"]}
    monkeypatch.delenv("RENDER_TEST_CORE_SERVICE_ID", raising=False)
    try:
        ledger._service_id_for_reconcile(spec)
        raised = False
    except ValueError:
        raised = True
    assert raised, "খালি env-এ হার্ডকোডেড default primary-তে ফলব্যাক করা যাবে না"

    monkeypatch.setenv("RENDER_TEST_CORE_SERVICE_ID", "not-a-srv-id")
    try:
        ledger._service_id_for_reconcile(spec)
        raised = False
    except ValueError:
        raised = True
    assert raised, "srv- বিন্যাসবহিত id প্রত্যাখ্যাত হবে"

    monkeypatch.setenv("RENDER_TEST_CORE_SERVICE_ID", "srv-dau7c9ek1f9s73almn0g")
    assert ledger._service_id_for_reconcile(spec) == "srv-dau7c9ek1f9s73almn0g"


def test_latest_live_deploy_skips_terminal_failed_records(monkeypatch):
    monkeypatch.setattr(ledger, "RENDER_API_KEY", "", raising=False)
    client = _FakeClient(
        [
            {"deploy": {"id": "d2", "status": "build_failed", "commit": {"id": "b" * 40}}},
            {"deploy": {"id": "d1", "status": "live", "commit": {"id": "a" * 40}}},
        ]
    )
    live = ledger.latest_live_deploy(client, "srv-x")
    assert deploy_commit(live) == "a" * 40  # records[0] নয় — সর্বশেষ live রেকর্ড

    all_failed = _FakeClient([{"deploy": {"id": "d2", "status": "build_failed"}}])
    assert ledger.latest_live_deploy(all_failed, "srv-x") == {}


def _patch_git_window(monkeypatch):
    """git window-এর বদলে নিয়ন্ত্রিত fixture — offline টেস্টে git subprocess নেই।"""
    monkeypatch.setattr(ledger, "git_log_window", lambda live_sha, head="HEAD": [], raising=True)
    monkeypatch.setattr(
        ledger, "git_log_window_all", lambda head="HEAD": [], raising=True
    )


def test_reconcile_unregistered_service_never_calls_render_api(monkeypatch):
    _patch_git_window(monkeypatch)
    monkeypatch.setenv("RENDER_API_KEY", "test-key")
    services = {"core": {"watch_paths": ["core/**"], "canonical_service_id_env": "RENDER_MISSING_ID"}}
    monkeypatch.setattr(ledger, "render_services", lambda: services, raising=True)
    monkeypatch.delenv("RENDER_MISSING_ID", raising=False)
    sentinel = _FakeClient([])  # এই client-এ কোনো কল হলে টেস্ট ব্যর্থ হবে
    monkeypatch.setattr(ledger, "RenderClient", lambda api_key: sentinel, raising=True)
    exit_code, rows, _report = ledger.reconcile(["core"], apply=False)
    assert sentinel.calls == [], "unregistered সার্ভিসে API কলই হবে না (wrong-service ফলব্যাক বন্ধ)"
    assert rows[0]["status"] == "unknown"
    assert exit_code == 1


def test_reconcile_live_record_without_commit_reports_no_commit(monkeypatch):
    _patch_git_window(monkeypatch)
    monkeypatch.setenv("RENDER_API_KEY", "test-key")
    monkeypatch.setenv("RENDER_TEST_CORE_SERVICE_ID", "srv-dau7c9ek1f9s73almn0g")
    services = {
        "core": {"watch_paths": ["core/**"], "canonical_service_id_env": "RENDER_TEST_CORE_SERVICE_ID"}
    }
    monkeypatch.setattr(ledger, "render_services", lambda: services, raising=True)
    client = _FakeClient([{"deploy": {"id": "d1", "status": "live", "commit": {}}}])
    monkeypatch.setattr(ledger, "RenderClient", lambda api_key: client, raising=True)
    exit_code, rows, _report = ledger.reconcile(["core"], apply=False)
    # আগে এখানে ভুল "missed" হয়ে বারবার force-redeploy dispatch হত; এখন unknown।
    assert rows[0]["status"] == "unknown"
    assert rows[0]["detail"] == ledger.detail_text("no_commit")
    assert exit_code == 1


def test_reconcile_terminal_failed_latest_is_unknown_not_in_sync(monkeypatch):
    _patch_git_window(monkeypatch)
    monkeypatch.setenv("RENDER_API_KEY", "test-key")
    monkeypatch.setenv("RENDER_TEST_CORE_SERVICE_ID", "srv-dau7c9ek1f9s73almn0g")
    services = {
        "core": {"watch_paths": ["core/**"], "canonical_service_id_env": "RENDER_TEST_CORE_SERVICE_ID"}
    }
    monkeypatch.setattr(ledger, "render_services", lambda: services, raising=True)
    client = _FakeClient([{"deploy": {"id": "d9", "status": "build_failed", "commit": {"id": "c" * 40}}}])
    monkeypatch.setattr(ledger, "RenderClient", lambda api_key: client, raising=True)
    exit_code, rows, _report = ledger.reconcile(["core"], apply=False)
    # আগে এই কেসটা খালি উইন্ডোতে "in-sync" দেখাত — missed-deploy ধরার ফিচারটাই মিস হত।
    assert rows[0]["status"] == "unknown"
    assert rows[0]["detail"] == ledger.detail_text("no_live_deploy")
    assert exit_code == 1


def test_reconcile_in_progress_record_keeps_loop_guard(monkeypatch):
    _patch_git_window(monkeypatch)
    monkeypatch.setenv("RENDER_API_KEY", "test-key")
    monkeypatch.setenv("RENDER_TEST_CORE_SERVICE_ID", "srv-dau7c9ek1f9s73almn0g")
    services = {
        "core": {"watch_paths": ["core/**"], "canonical_service_id_env": "RENDER_TEST_CORE_SERVICE_ID"}
    }
    monkeypatch.setattr(ledger, "render_services", lambda: services, raising=True)
    client = _FakeClient(
        [{"deploy": {"id": "d2", "status": "build_in_progress", "commit": {"id": "z" * 40}}}]
    )
    monkeypatch.setattr(ledger, "RenderClient", lambda api_key: client, raising=True)
    exit_code, rows, _report = ledger.reconcile(["core"], apply=False)
    assert rows[0]["status"] == "in-progress"
    assert exit_code == 0  # in-progress কোনো unknown নয় — শুধু অপেক্ষা


# ---------------------------------------------------------------------------
# ইস্যু #1173-B রিভিউ-ফিক্স টেস্ট: HTTP 404 = stale/retired Render service-ID —
# পুরো ledger fail নয়, স্পষ্ট 'stale-service' রেকর্ড + ::warning:: (ড্রিফ্ট-মাস্ক নয়);
# 404 ছাড়া আসল API ব্যর্থতা আগের মতোই fail (unknown, exit 1)।
# ---------------------------------------------------------------------------


def test_reconcile_http_404_marks_stale_service_and_does_not_fail(monkeypatch, capsys):
    _patch_git_window(monkeypatch)
    monkeypatch.setenv("RENDER_API_KEY", "test-key")
    monkeypatch.setenv("RENDER_TEST_CORE_SERVICE_ID", "srv-dau7c9ek1f9s73almn0g")
    services = {
        "core": {"watch_paths": ["core/**"], "canonical_service_id_env": "RENDER_TEST_CORE_SERVICE_ID"}
    }
    monkeypatch.setattr(ledger, "render_services", lambda: services, raising=True)
    client = _FakeApiErrorClient(404)
    monkeypatch.setattr(ledger, "RenderClient", lambda api_key: client, raising=True)
    exit_code, rows, report = ledger.reconcile(["core"], apply=False)
    # বাংলা (#1173-B): 404 = stale/retired service-ID — স্পষ্ট 'stale-service' রেকর্ড,
    # পুরো reconcile fail নয় (exit 0), ড্রিফ্ট-মাস্ক নয় (::warning:: দৃশ্যমান)।
    assert rows[0]["status"] == "stale-service"
    assert rows[0]["service_id"] == "srv-dau7c9ek1f9s73almn0g"
    assert rows[0]["detail"] == ledger.detail_text("stale_service")
    assert exit_code == 0  # stale-service কোনো unknown নয় — ledger fail করে না
    assert any("stale-service" in line for line in report.splitlines())
    err = capsys.readouterr().err
    assert "::warning::" in err


def test_reconcile_non_404_api_error_still_fails(monkeypatch):
    _patch_git_window(monkeypatch)
    monkeypatch.setenv("RENDER_API_KEY", "test-key")
    monkeypatch.setenv("RENDER_TEST_CORE_SERVICE_ID", "srv-dau7c9ek1f9s73almn0g")
    services = {
        "core": {"watch_paths": ["core/**"], "canonical_service_id_env": "RENDER_TEST_CORE_SERVICE_ID"}
    }
    monkeypatch.setattr(ledger, "render_services", lambda: services, raising=True)
    client = _FakeApiErrorClient(500, "Render API GET /services/x/deploys failed: HTTP 500")
    monkeypatch.setattr(ledger, "RenderClient", lambda api_key: client, raising=True)
    exit_code, rows, _report = ledger.reconcile(["core"], apply=False)
    # আসল API ব্যর্থতা (404 ছাড়া) আগের মতোই fail — মাস্ক নয়।
    assert rows[0]["status"] == "unknown"
    assert rows[0]["detail"] == ledger.detail_text("api_error")
    assert exit_code == 1
