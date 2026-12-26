# -*- coding: utf-8 -*-
"""Unit tests for ops/ci/render_mesh_parity.py (mesh-wide Render release parity gate).

# বাংলা মন্তব্য: রেন্ডার মেশ প্যারিটি গেটের অফলাইন ইউনিট টেস্ট - Git এবং Render API
# মক করে সব স্ট্যাটাস পাথ (verified, drift, no_credential, skipped, fail-open) যাচাই করা হয়।
"""

from __future__ import annotations

import json
from unittest.mock import Mock, patch
import pytest

from ops.ci import render_mesh_parity


def test_fail_open_flag(monkeypatch):
    monkeypatch.delenv("MESH_PARITY_FAIL_OPEN", raising=False)
    assert not render_mesh_parity.fail_open()

    monkeypatch.setenv("MESH_PARITY_FAIL_OPEN", "1")
    assert render_mesh_parity.fail_open()

    monkeypatch.setenv("MESH_PARITY_FAIL_OPEN", "0")
    assert not render_mesh_parity.fail_open()


def test_env_first(monkeypatch):
    monkeypatch.delenv("KEY_A", raising=False)
    monkeypatch.delenv("KEY_B", raising=False)
    assert render_mesh_parity.env_first("KEY_A", "KEY_B") == ""

    monkeypatch.setenv("KEY_B", "value_b")
    assert render_mesh_parity.env_first("KEY_A", "KEY_B") == "value_b"

    monkeypatch.setenv("KEY_A", "value_a")
    assert render_mesh_parity.env_first("KEY_A", "KEY_B") == "value_a"


def test_path_hit():
    assert render_mesh_parity.path_hit(["core/main.py"], ["core/*"])
    assert not render_mesh_parity.path_hit(["browser/app.py"], ["core/*"])
    assert render_mesh_parity.path_hit(["docs/index.md"], ["*.md", "docs/*"])


def test_load_render_services():
    services = render_mesh_parity.load_render_services()
    assert isinstance(services, list)
    assert len(services) > 0
    for s in services:
        assert s.get("platform") == "render"
        assert s.get("status") != "retired"
        assert "name" in s


def test_main_skipped_when_no_service_ids(monkeypatch, capsys):
    # বাংলা মন্তব্য: কোনো সার্ভিস আইডি এনভ না থাকলে সব সার্ভিস skipped হিসেবে মার্ক হবে এবং পাস করবে
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("MESH_PARITY_FAIL_OPEN", raising=False)

    for env_var in [
        "RENDER_API_SERVICE_ID", "RENDER_SCRAPER_SERVICE_ID", "RENDER_MCP_SERVICE_ID",
        "RENDER_CORE_SERVICE_ID", "RENDER_WORKER_SERVICE_ID", "RENDER_BRAIN_SERVICE_ID",
        "RENDER_CI_RUNNER_SERVICE_ID"
    ]:
        monkeypatch.delenv(env_var, raising=False)

    with patch("ops.ci.render_mesh_parity.subprocess.run") as mock_run:
        mock_proc = Mock()
        mock_proc.stdout = "1234567890abcdef1234567890abcdef12345678\n"
        mock_proc.returncode = 0
        mock_run.return_value = mock_proc

        code = render_mesh_parity.main()
        assert code == 0

    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["blocking"] == 0
    assert all(r["status"] == "skipped" for r in data["rows"])


def _drift_setup(monkeypatch, trigger_side_effect=None, fail_open=False, summary_path=None):
    """Shared drift scenario: live != path-expected. Returns (code, expected, drift, mocks)."""
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    if summary_path is not None:
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))
    monkeypatch.delenv("MESH_PARITY_FAIL_OPEN", raising=False)
    if fail_open:
        monkeypatch.setenv("MESH_PARITY_FAIL_OPEN", "1")
    monkeypatch.setenv("RENDER_API_SERVICE_ID", "srv-12345")
    monkeypatch.setenv("RENDER_API_KEY", "rnd_test_key")

    sha_expected = "a" * 40
    sha_drift = "b" * 40

    services_patch = patch("ops.ci.render_mesh_parity.load_render_services")
    expected_patch = patch("ops.ci.render_mesh_parity.path_expected_commit", return_value=sha_expected)
    client_cls_patch = patch("ops.ci.render_mesh_parity.RenderClient")
    live_patch = patch(
        "ops.ci.render_mesh_parity.latest_live",
        return_value=({"status": "live", "commit": {"id": sha_drift}}, ""),
    )
    ancestor_patch = patch("ops.ci.render_mesh_parity.is_ancestor", return_value=False)
    subprocess_patch = patch("ops.ci.render_mesh_parity.subprocess.run")

    mocks = {}
    with services_patch as ms, expected_patch, client_cls_patch as mc, live_patch, ancestor_patch, subprocess_patch as mr:
        ms.return_value = [{
            "name": "api",
            "canonical_service_id_env": "RENDER_API_SERVICE_ID",
            "canonical_api_key_env": "RENDER_API_KEY",
            "watch_paths": ["gateway/*"],
            "exclude_paths": [],
        }]
        mock_proc = Mock()
        mock_proc.stdout = "c" * 40 + "\n"
        mock_proc.returncode = 0
        mr.return_value = mock_proc

        client_instance = Mock()
        if trigger_side_effect is not None:
            client_instance.trigger_deploy.side_effect = trigger_side_effect
        else:
            client_instance.trigger_deploy.return_value = {"id": "dep-ok"}
        mc.return_value = client_instance
        mocks["client"] = client_instance

        code = render_mesh_parity.main()
    return code, sha_expected, sha_drift, mocks


def test_created_deploy_is_polled_until_live(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setenv("RENDER_API_SERVICE_ID", "srv-12345")
    monkeypatch.setenv("RENDER_API_KEY", "rnd_test_key")
    expected = "a" * 40
    live = {"status": "live", "commit": {"id": expected}}
    created = {"status": "created"}

    with patch("ops.ci.render_mesh_parity.load_render_services", return_value=[{
        "name": "api", "canonical_service_id_env": "RENDER_API_SERVICE_ID",
        "canonical_api_key_env": "RENDER_API_KEY", "watch_paths": ["gateway/*"], "exclude_paths": [],
    }]), patch("ops.ci.render_mesh_parity.path_expected_commit", return_value=expected), \
            patch("ops.ci.render_mesh_parity.RenderClient"), \
            patch("ops.ci.render_mesh_parity.latest_live", side_effect=[(created, ""), (live, "")]) as latest, \
            patch("ops.ci.render_mesh_parity.time.monotonic", return_value=1), \
            patch("ops.ci.render_mesh_parity.time.sleep") as sleep, \
            patch("ops.ci.render_mesh_parity.subprocess.run", return_value=Mock(returncode=0, stdout="c" * 40 + "\n")):
        assert render_mesh_parity.main() == 0

    assert latest.call_count == 2
    sleep.assert_called_once_with(15)
    data = json.loads(capsys.readouterr().out)
    assert data["rows"][0]["status"] == "verified"


def test_summary_table_shows_both_shas(monkeypatch, tmp_path):
    # বাংলা (২০২৬-১২-১২): SHA-গুলো `rows` থেকে সরানো হয়েছে (taint চেইন ভাঙতে),
    # কিন্তু মানুষকে তথ্য দিতে হবে — summary টেবিলে দুটোই ৮-অক্ষরে দেখাবে।
    summary = tmp_path / "summary.md"
    code, sha_expected, sha_drift, _mocks = _drift_setup(monkeypatch, summary_path=summary)
    assert code == 0
    table = summary.read_text(encoding="utf-8")
    assert sha_expected[:8] in table, "path-expected SHA টেবিলে থাকতে হবে"
    assert sha_drift[:8] in table, "live SHA টেবিলে থাকতে হবে"


def test_rows_never_carry_api_sourced_commit_values(monkeypatch, capsys):
    # বাংলা (২০২৬-১২-১২, মূল চুক্তি): `rows` হলো একমাত্র গঠন যা অপরিবর্তিত
    # `json.dumps` আর summary টেবিলে যায়। সেখানে কোনো commit/SHA ফিল্ড থাকলে
    # CodeQL-এর taint চেইন API → rows → print অক্ষত থাকে। তাই `rows`-এ
    # `live_commit`/`expected_commit`/`sha` ধরনের চাবি থাকাই যাবে না।
    code, _sha_expected, _sha_drift, _mocks = _drift_setup(monkeypatch)
    assert code in (0, 1)
    data = json.loads(capsys.readouterr().out)
    for row in data["rows"]:
        assert set(row) <= {"service", "service_id", "status", "detail"}, row


def test_api_error_row_survives_without_commit_keys(monkeypatch, capsys):
    # বাংলা: API ব্যর্থতােও row-এ commit-সদৃশ কিছু থাকবে না।
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setenv("RENDER_API_SERVICE_ID", "srv-12345")
    monkeypatch.setenv("RENDER_API_KEY", "rnd_test_key")
    with patch("ops.ci.render_mesh_parity.load_render_services") as ms, \
            patch("ops.ci.render_mesh_parity.path_expected_commit", return_value="a" * 40), \
            patch("ops.ci.render_mesh_parity.RenderClient"), \
            patch("ops.ci.render_mesh_parity.latest_live", return_value=(None, "Boom: render said no")), \
            patch("ops.ci.render_mesh_parity.subprocess.run") as mr:
        ms.return_value = [{
            "name": "api",
            "canonical_service_id_env": "RENDER_API_SERVICE_ID",
            "canonical_api_key_env": "RENDER_API_KEY",
            "watch_paths": ["gateway/*"],
            "exclude_paths": [],
        }]
        mr.return_value = Mock(returncode=0, stdout="c" * 40 + "\n")
        assert render_mesh_parity.main() == 1
    data = json.loads(capsys.readouterr().out)
    assert data["rows"][0]["status"] == "api_error"
    assert set(data["rows"][0]) <= {"service", "service_id", "status", "detail"}


def test_missing_credential_row_does_not_leak_registry_value(monkeypatch, capsys):
    # বাংলা: লেবেল-ফাংশন ঠিক থাকলেও row-এ কাঁচা মান ঢুকলে লাভ নেই — এন্ড-টু-এন্ড যাচাই।
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("RENDER_API_KEY", raising=False)
    monkeypatch.delenv("RENDER_MCP_API_KEY", raising=False)
    monkeypatch.delenv("RENDER_API_SERVICE_ID", raising=False)
    evil = "RENDER_API_KEY\n::error::forged"
    with patch("ops.ci.render_mesh_parity.load_render_services") as ms, \
            patch("ops.ci.render_mesh_parity.path_expected_commit", return_value="a" * 40), \
            patch("ops.ci.render_mesh_parity.subprocess.run") as mr:
        ms.return_value = [{
            "name": "api",
            "canonical_service_id_env": "RENDER_API_SERVICE_ID",
            "canonical_api_key_env": evil,
            "watch_paths": ["gateway/*"],
            "exclude_paths": [],
        }]
        monkeypatch.setenv("RENDER_API_SERVICE_ID", "srv-1")
        mr.return_value = Mock(returncode=0, stdout="c" * 40 + "\n")
        code = render_mesh_parity.main()
    # বাংলা: `no_credential` blocking — credential নেই মানে যাচাই করা যায়নি,
    # তাই exit 1 (fail-closed)। এখানে লক্ষ্য ফাঁস নয়, সেটাই দৃঢ়ভাবে আছে।
    assert code == 1
    data = json.loads(capsys.readouterr().out)
    assert data["rows"][0]["status"] == "no_credential"
    assert "forged" not in json.dumps(data)
    assert data["rows"][0]["detail"] == "no_api_key"
    assert "configured env var" not in json.dumps(data)


def test_safe_sha_rejects_non_hex():
    assert render_mesh_parity.safe_sha("b" * 40) == "b" * 8
    assert render_mesh_parity.safe_sha("</script>") == "—"
    assert render_mesh_parity.safe_sha(None) == "—"
    assert render_mesh_parity.safe_sha("Z" * 40) == "—"


def test_main_redeploy_triggered_not_blocking(monkeypatch, capsys):
    # বাংলা মন্তব্য: drift হলে auto-redeploy ট্রিগার হয় (commit_id পিন) — সফল হলে
    # gate fail করে না (mismatch → redeploy contract), status=redeploy_triggered।
    code, sha_expected, sha_drift, mocks = _drift_setup(monkeypatch)
    assert code == 0
    mocks["client"].trigger_deploy.assert_called_once_with(commit_id=sha_expected)

    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["blocking"] == 0
    assert data["redeploy_triggered"] == 1
    assert data["rows"][0]["status"] == "redeploy_triggered"
    assert "auto-redeploy" in render_mesh_parity.detail_text(data["rows"][0]["detail"])


def test_main_blocking_when_redeploy_trigger_fails(monkeypatch, capsys):
    # বাংলা মন্তব্য: auto-redeploy ট্রিগার ব্যর্থ হলে সৎ drift → blocking (fail-closed)।
    code, sha_expected, sha_drift, mocks = _drift_setup(
        monkeypatch, trigger_side_effect=RuntimeError("render api down")
    )
    assert code == 1

    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["blocking"] == 1
    assert data["rows"][0]["status"] == "drift"
    assert data["rows"][0]["detail"] == "redeploy_failed"
    assert "auto-redeploy failed" in render_mesh_parity.detail_text("redeploy_failed")
    # বাংলা (২০২৬-১২-১২): এই drift-শাখার site-টাই ছিল বাদ পড়া দ্বিতীয় বাগ —
    # `trig_exc`-এর টেক্সট (`"render api down"`) লগে যেতে পারবে না, শুধু টাইপ-নাম।
    assert data["rows"][0]["detail"] == "redeploy_failed"
    assert "render api down" not in data["rows"][0]["detail"]

    # fail-open থাকলে trigger-fail-ও reporting-only
    code_fail_open, *_ = _drift_setup(
        monkeypatch, trigger_side_effect=RuntimeError("render api down"), fail_open=True
    )
    assert code_fail_open == 0


def _failed_deploy_setup(monkeypatch, trigger_side_effect=None):
    """বাংলা: `core` সার্ভিসের সর্বশেষ ডিপ্লয় live নয় (update_failed) — দৈনন্দিন ঘটনা।"""
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("MESH_PARITY_FAIL_OPEN", raising=False)
    monkeypatch.setenv("RENDER_API_SERVICE_ID", "srv-12345")
    monkeypatch.setenv("RENDER_API_KEY", "rnd_test_key")

    sha_expected = "a" * 40
    mocks = {}
    with patch("ops.ci.render_mesh_parity.load_render_services") as ms, \
            patch("ops.ci.render_mesh_parity.path_expected_commit", return_value=sha_expected), \
            patch("ops.ci.render_mesh_parity.RenderClient") as mc, \
            patch("ops.ci.render_mesh_parity.latest_live",
                  return_value=({"status": "update_failed"}, "")), \
            patch("ops.ci.render_mesh_parity.subprocess.run") as mr:
        ms.return_value = [{
            "name": "core",
            "canonical_service_id_env": "RENDER_API_SERVICE_ID",
            "canonical_api_key_env": "RENDER_API_KEY",
            "watch_paths": ["core/*"],
            "exclude_paths": [],
        }]
        mock_proc = Mock()
        mock_proc.stdout = "c" * 40 + "\n"
        mock_proc.returncode = 0
        mr.return_value = mock_proc

        client_instance = Mock()
        if trigger_side_effect is not None:
            client_instance.trigger_deploy.side_effect = trigger_side_effect
        else:
            client_instance.trigger_deploy.return_value = {"id": "dep-retry"}
        mc.return_value = client_instance
        mocks["client"] = client_instance

        code = render_mesh_parity.main()
    return code, sha_expected, mocks


def test_main_failed_deploy_triggers_redeploy_not_blocking(monkeypatch, capsys):
    # বাংলা (২০২৬-১২-১২ root-cause fix): আগে `update_failed` হলে গেট শুধু
    # `not_live` রিপোর্ট করে চলে যেত — কিছুই করত না, অথচ main লাল হয়ে থাকত।
    # এখন drift-এর মতোই path-expected SHA-তে অটো-রিডিপ্লয় হয় এবং সফল হলে gate
    # আর blocking নয়।
    code, sha_expected, mocks = _failed_deploy_setup(monkeypatch)
    assert code == 0
    mocks["client"].trigger_deploy.assert_called_once_with(commit_id=sha_expected)

    data = json.loads(capsys.readouterr().out)
    assert data["blocking"] == 0
    assert data["rows"][0]["status"] == "redeploy_triggered"
    assert data["rows"][0]["detail"] == "redeploy_ok"
    assert "auto-redeploy" in render_mesh_parity.detail_text("redeploy_ok")


def test_main_failed_deploy_redeploy_trigger_failure_stays_blocking(monkeypatch, capsys):
    # বাংলা: অটো-রিডিপ্লয়ও ব্যর্থ হলে সৎ blocking (fail-closed) — নাহলে ভাঙা
    # সার্ভিস চুপচাপ "সবুজ" দেখাত।
    code, _sha, mocks = _failed_deploy_setup(
        monkeypatch, trigger_side_effect=RuntimeError("render api down"))
    assert code == 1
    mocks["client"].trigger_deploy.assert_called_once()

    data = json.loads(capsys.readouterr().out)
    assert data["blocking"] == 1
    assert data["rows"][0]["status"] == "not_live"
    assert "auto-redeploy failed" in render_mesh_parity.detail_text(data["rows"][0]["detail"])
    # বাংলা: exception-এর কাঁচা টেক্সট নয় — শুধু টাইপ-নাম (একই নিয়ম দুই শাখায়)।
    assert data["rows"][0]["detail"] == "redeploy_failed"
    assert "render api down" not in data["rows"][0]["detail"]


def test_main_ci_runner_auxiliary_skipped(monkeypatch, capsys):
    # বাংলা মন্তব্য: ci-runner সার্ভিস সাসপেন্ডেড হওয়ায় অটো-ডেপ্লয় থেকে বাদ থাকে (plan_render_deploys.py:69)
    # তাই প্যারিটি গেটে এটি ড্রিফ্ট তৈরি না করে সরাসরি skipped হিসেবে গণ্য হবে
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("MESH_PARITY_FAIL_OPEN", raising=False)
    monkeypatch.setenv("RENDER_CI_RUNNER_SERVICE_ID", "srv-ci-runner-123")
    monkeypatch.setenv("RENDER_API_KEY_PAYKARI", "rnd_test_key")

    with patch("ops.ci.render_mesh_parity.load_render_services") as mock_services:
        mock_services.return_value = [{
            "name": "ci-runner",
            "canonical_service_id_env": "RENDER_CI_RUNNER_SERVICE_ID",
            "canonical_api_key_env": "RENDER_API_KEY_PAYKARI",
            "watch_paths": ["ops/ci/**"],
            "exclude_paths": [],
        }]

        with patch("ops.ci.render_mesh_parity.path_expected_commit", return_value="a" * 40):
            with patch("ops.ci.render_mesh_parity.subprocess.run") as mock_run:
                mock_proc = Mock()
                mock_proc.stdout = "c" * 40 + "\n"
                mock_proc.returncode = 0
                mock_run.return_value = mock_proc

                code = render_mesh_parity.main()
                assert code == 0

    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["blocking"] == 0
    assert data["rows"][0]["status"] == "skipped"
    assert "suspended by owner" in render_mesh_parity.detail_text(data["rows"][0]["detail"])


@pytest.fixture
def short_history(tmp_path, monkeypatch):
    # বাংলা মন্তব্য (#1502): isolated local Git fixture; target repo/network/Render নয়।
    import subprocess

    subprocess.run(["git", "init", "--quiet", "-b", "main", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)

    def commit(files):
        for name, body in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
        subprocess.run(["git", "add", "--all"], check=True)
        subprocess.run(["git", "-c", "user.name=OfflineFixture", "-c", "user.email=fixture@example.invalid",
                        "commit", "--quiet", "-m", "offline history fixture"], check=True)
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()

    return commit


def test_squashed_root_commit_is_valid_path_evidence(short_history):
    root = short_history({"core/services/brain/main.py": "# initial fixture\n"})
    assert render_mesh_parity.path_expected_commit(["core/services/brain/**"], []) == root


def test_unrelated_commit_after_squash_keeps_root_evidence(short_history):
    root = short_history({"browser/main.py": "# initial fixture\n"})
    short_history({"docs/note.txt": "unrelated fixture\n"})
    assert render_mesh_parity.path_expected_commit(["browser/**"], []) == root


def test_excluded_file_does_not_hide_other_watched_changes(short_history):
    short_history({"core/main.py": "# before\n"})
    newest = short_history({"core/main.py": "# after\n", "core/generated.py": "# excluded fixture\n"})
    assert render_mesh_parity.path_expected_commit(["core/**"], ["core/generated.py"]) == newest


def test_excluded_only_change_does_not_advance_expected_commit(short_history):
    root = short_history({"core/main.py": "# unchanged\n"})
    short_history({"core/generated.py": "# excluded fixture\n"})
    assert render_mesh_parity.path_expected_commit(["core/**"], ["core/generated.py"]) == root


def test_history_window_without_evidence_stays_unknown(short_history, monkeypatch):
    short_history({"browser/main.py": "# outside window\n"})
    short_history({"docs/note.txt": "no service evidence\n"})
    monkeypatch.setattr(render_mesh_parity, "LOG_DEPTH", 1)
    assert render_mesh_parity.path_expected_commit(["browser/**"], []) is None


def test_git_diff_failure_is_not_silently_empty_evidence(short_history):
    import subprocess

    short_history({"browser/main.py": "# valid history\n"})
    with pytest.raises(subprocess.CalledProcessError):
        render_mesh_parity.commit_files("nonexistent-fixture-revision")


def test_main_expected_unknown_is_not_blocking(monkeypatch, capsys):
    # বাংলা মন্তব্য (#1502): ছোট history-তে expected নির্ণয় অসম্ভব হলে gate লাল
    # করবে না — status=expected_unknown, UNKNOWN গণ্য; সত্যি drift আগের মত
    # blocking। লাইভ-প্রমাণ: squash-পরবর্তী "expected_unknown — no commit matching
    # watch_paths in last 300" main-এ ১২ বার fail করেছিল।
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("MESH_PARITY_FAIL_OPEN", raising=False)
    monkeypatch.setenv("RENDER_API_SERVICE_ID", "srv-api-123")
    monkeypatch.setenv("RENDER_API_KEY", "rnd_test_key")

    with patch("ops.ci.render_mesh_parity.load_render_services") as mock_services:
        mock_services.return_value = [{
            "name": "api",
            "canonical_service_id_env": "RENDER_API_SERVICE_ID",
            "canonical_api_key_env": "RENDER_API_KEY",
            "watch_paths": ["gateway/*"],
            "exclude_paths": [],
        }]
        with patch("ops.ci.render_mesh_parity.path_expected_commit", return_value=None):
            with patch("ops.ci.render_mesh_parity.subprocess.run") as mock_run:
                mock_proc = Mock()
                mock_proc.stdout = "c" * 40 + "\n"
                mock_proc.returncode = 0
                mock_run.return_value = mock_proc

                code = render_mesh_parity.main()
                assert code == 0

    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["blocking"] == 0
    assert data["rows"][0]["status"] == "expected_unknown"
    assert "UNKNOWN, not FAIL" in render_mesh_parity.detail_text(data["rows"][0]["detail"])


# ── CodeQL taint hardening (২০২৬-১২-১২): API-rerresponse কখনোই লগে হুবহু যাবে না ──────────


def test_api_error_detail_never_carries_api_response_text(monkeypatch):
    """বাংলা: `latest_live`-এর ব্যর্থতা `str(exc)` হিসেবে লগে যেত — API রেসপন্সের
    ভেতরের টেক্সট (host/টোকেন-অংশসহ) ফাঁস হতে পারত। এখন শুধু টাইপ-নাম।"""
    from ops.ci import render_mesh_parity as rmp

    # বাংলা: `latest_live` শুধু RenderApiError/OSError/ValueError গিলে ফেলে —
    # তাই টেস্টেও সেই শ্রেণি ব্যবহার করি (অন্য exception caller-এর কাছে যাওয়াই সঠিক)।
    class Boom(render_mesh_parity.RenderApiError):
        pass

    class FakeClient:
        def get_latest_deploy(self, _svc_id):
            raise Boom("secret-token=abc123 host=internal.render.internal")

    record, error = rmp.latest_live(FakeClient(), "srv-1")
    assert record is None
    assert "secret-token" not in error, "API মেসেজের টেক্সট লগে যাবে না"
    assert "internal.render.internal" not in error, "ভেতরের host ফাঁস হবে না"
    assert "Boom" in error, "কোন শ্রেণির ব্যর্থতা — সেটুকু থাকা উচিত"


def test_unrecognized_deploy_status_is_not_echoed(monkeypatch, capsys):
    """বাংলা: API থেকে আসা অজানা status স্ট্রিং step-summary/print-এ হুবহু যাবে না।"""
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setenv("RENDER_API_SERVICE_ID", "srv-1")
    monkeypatch.setenv("RENDER_API_KEY", "rnd_x")
    payload = "</script><img src=x>"      # প্রতিবেশী-ইনজেকশনের প্রচেষ্টা

    with patch("ops.ci.render_mesh_parity.load_render_services") as ms, \
            patch("ops.ci.render_mesh_parity.path_expected_commit", return_value="a" * 40), \
            patch("ops.ci.render_mesh_parity.RenderClient"), \
            patch("ops.ci.render_mesh_parity.latest_live",
                  return_value=({"status": payload}, "")), \
            patch("ops.ci.render_mesh_parity.subprocess.run") as mr:
        ms.return_value = [{"name": "core", "canonical_service_id_env": "RENDER_API_SERVICE_ID",
                            "canonical_api_key_env": "RENDER_API_KEY",
                            "watch_paths": ["core/*"], "exclude_paths": []}]
        mr.return_value = Mock(returncode=0, stdout="c" * 40 + "\n")
        rmp_code = render_mesh_parity.main()

    out = capsys.readouterr().out
    data = json.loads(out)
    assert rmp_code == 1, "blocking থাকা উচিত"
    assert payload not in out, "অজানা status হুবহু আউটপুটে যাবে না"
    # বাংলা (২০২৬-১২-১২): status এখন আর detail-এ যায়ই না — `detail` শুধু শ্রেণি-কোড
    # (`not_live`), আর टेক্সট আসে ধ্রুবক ক্যাটালগ থেকে। তাই "unrecognized" শব্দটি
    # summary-এ থাকবে না; চুক্তি হলো неизвестное status কোথাও হুবহু যাবে না।
    assert data["rows"][0]["detail"] == "not_live"
    assert "unrecognized" not in out and "script" not in out.lower()
    assert render_mesh_parity.DEPLOY_STATUS_ALLOWLIST, "allowlist থাকা বাঞ্ছনীয়"


def test_safe_token_strips_control_chars_and_caps_length():
    """বাংলা: API থেকে আসা মান লগে বসানোর আগে একক sanitizer দিয়ে যায় —
    HTML/স্ক্রিপ্ট, নিউলাইন (লগ-ইনজেকশন), আর অতিদীর্ঘ মান আটকায়।"""
    from ops.ci.render_mesh_parity import safe_token

    assert safe_token("</script><img src=x>") == "/scriptimg src=x"
    assert "\n" not in safe_token("a\nb")
    assert len(safe_token("a" * 500)) == 60, "ডিফল্ট সীমা ৬০"
    assert safe_token("") == "n/a"
    assert safe_token(None) == "n/a"
    # আসল SHA-রূপ অটুট থাকে (স্যানিটাইজে নষ্ট হয় না)
    sha = "a" * 40
    assert safe_token(sha) == sha


def test_detail_is_a_catalog_code_never_a_built_string():
    """বাংলা (২০২৬-১২-১২, চূড়ান্ত root cause): CodeQL-এর code-flow দেখিয়েছে taint
    `row["detail"]` → sink — অর্থাৎ `rows`-এ dinamically-built স্ট্রিং থাকলেই চেইন
    জীবিত। তাই `detail` এখন শুধু শ্রেণি-কোড; পাঠ্য আসে ধ্রুবক ক্যাটালগ থেকে।"""
    for code in render_mesh_parity._SAFE_CODES:
        assert isinstance(render_mesh_parity.detail_text(code), str)
        assert render_mesh_parity.detail_text(code) != "n/a"


def test_detail_text_fails_closed_for_unknown_or_injected_codes():
    # বাংলা: অচেনা/ইনজেক্টেড কোড কখনো প্রতিধ্বনি হয় না।
    for evil in ("<script>x</script>", "", "no_api_key\n::error::forged", None, 42):
        assert render_mesh_parity.detail_text(evil) == "n/a"


def test_rows_detail_values_are_all_known_codes(monkeypatch, capsys):
    # বাংলা: এন্ড-টু-এন্ড — प्रत्येक row-এর detail ক্যাটালগের ভেতরেই থাকে।
    code, _sha_expected, _sha_drift, _mocks = _drift_setup(monkeypatch)
    assert code in (0, 1)
    data = json.loads(capsys.readouterr().out)
    for row in data["rows"]:
        assert row["detail"] in render_mesh_parity._SAFE_CODES, row


def test_blue_green_standby_deferred_when_sibling_verified(monkeypatch, capsys):
    """Classic Blue-Green: sibling verified হলে warm-rollback স্লটে auto-redeploy হয় না।"""
    sha_expected = "a" * 40
    sha_old = "b" * 40
    monkeypatch.setenv("RENDER_API_SERVICE_ID", "srv-blue")
    monkeypatch.setenv("RENDER_API_KEY_5", "rnd-blue")
    monkeypatch.setenv("RENDER_CORE_SERVICE_ID", "srv-green")
    monkeypatch.setenv("RENDER_API_KEY_1", "rnd-green")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    services = [
        {
            "name": "api_blue",
            "platform": "render",
            "canonical_service_id_env": "RENDER_API_SERVICE_ID",
            "canonical_api_key_env": "RENDER_API_KEY_5",
            "watch_paths": ["core/**"],
            "exclude_paths": [],
        },
        {
            "name": "api_green",
            "platform": "render",
            "canonical_service_id_env": "RENDER_CORE_SERVICE_ID",
            "canonical_api_key_env": "RENDER_API_KEY_1",
            "watch_paths": ["core/**"],
            "exclude_paths": [],
        },
    ]

    def fake_latest_live(_client, svc_id):
        if svc_id == "srv-blue":
            return {"status": "live", "commit": {"id": sha_old}}, ""
        return {"status": "live", "commit": {"id": sha_expected}}, ""

    with patch("ops.ci.render_mesh_parity.load_render_services", return_value=services), \
            patch("ops.ci.render_mesh_parity.path_expected_commit", return_value=sha_expected), \
            patch("ops.ci.render_mesh_parity.RenderClient") as mock_client_cls, \
            patch("ops.ci.render_mesh_parity.latest_live", side_effect=fake_latest_live), \
            patch("ops.ci.render_mesh_parity.is_ancestor", return_value=False), \
            patch("ops.ci.render_mesh_parity.subprocess.run") as mock_run:
        mock_run.return_value.stdout = sha_expected + "\n"
        mock_run.return_value.returncode = 0
        code = render_mesh_parity.main()

    assert code == 0
    mock_client_cls.return_value.trigger_deploy.assert_not_called()
    data = json.loads(capsys.readouterr().out)
    by_svc = {r["service"]: r for r in data["rows"]}
    assert by_svc["api_green"]["status"] == "verified"
    assert by_svc["api_blue"]["status"] == "skipped"
    assert by_svc["api_blue"]["detail"] == "standby_deferred"
