"""বাস্তব gh subprocess boundary-তে ভিন্ন retry/authorization চুক্তি যাচাই।"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.ci import gh_transport, merge_gate, owner_approval, sync_pr_queue_labels, tracker_freshness

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def fake_gh(tmp_path, monkeypatch):
    binary = tmp_path / "gh"
    binary.write_text(f"#!{sys.executable}\n" + '''
import json, os, sys
from pathlib import Path
p = Path(os.environ["FAKE_GH_LOG"])
rows = p.read_text().splitlines() if p.exists() else []
token = os.environ.get("GH_TOKEN", "")
with p.open("a") as stream:
    stream.write(json.dumps({"args": sys.argv[1:], "token": token, "input": sys.stdin.read()}) + "\\n")
mode = os.environ.get("FAKE_GH_MODE", "success")
if mode == "transient" and not rows:
    print("gh: HTTP 503", file=sys.stderr); sys.exit(1)
if mode == "transient2" and len(rows) < 2:
    print("gh: HTTP 502", file=sys.stderr); sys.exit(1)
if mode == "forbidden" and token != "fixture-fallback":
    print("gh: Resource not accessible (HTTP 403)", file=sys.stderr); sys.exit(1)
if mode == "always_error":
    print("fixture-secret gh: forbidden (HTTP 403)", file=sys.stderr); sys.exit(1)
print(os.environ.get("FAKE_GH_RESULT", "{}"), end="")
''')
    binary.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    monkeypatch.setenv("GH_TOKEN", "fixture-primary")
    monkeypatch.delenv("GH_FALLBACK_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(gh_transport.time, "sleep", lambda _: None)

    def calls():
        return [json.loads(row) for row in log.read_text().splitlines()] if log.exists() else []
    return calls


def test_queue_retries_only_transient_read(fake_gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_MODE", "transient")
    assert sync_pr_queue_labels._gh(["api", "repos/o/r"]) == "{}"
    assert [call["args"] for call in fake_gh()] == [["api", "repos/o/r"]] * 2


def test_landing_reads_survive_two_transient_failures_with_backoff(fake_gh, monkeypatch):
    """বাংলা (#2040): landing-এর একক 5xx-এ Rank 1 আটকে থাকত — এখন GET ৩ বার (backoff), তারপরই ব্যর্থ।"""
    from scripts.ci import tiny_brain_pr_guard as guard

    sleeps = []
    monkeypatch.setattr(gh_transport.time, "sleep", sleeps.append)
    monkeypatch.setenv("FAKE_GH_MODE", "transient2")
    monkeypatch.setenv("FAKE_GH_RESULT", '{"ok": true}')
    assert guard.read_api("repos/o/r/pulls/1") == {"ok": True}
    assert [call["args"] for call in fake_gh()] == [["api", "repos/o/r/pulls/1"]] * 3
    # বাংলা (২০২৬-১২-১২ flaky): `gh_transport.time` = global `time` — patch-টা subprocess-এর নিজের Popen.wait
    # poll-ও (০.০০১s→০.০৫s) ধরে, child ধীরে শেষ হলে হাজারো ক্ষুদ্র sleep জমে। backoff মানে ≥১s-এর sleep-গুলো।
    assert [pause for pause in sleeps if pause >= 1] == [1, 3]


def test_landing_reads_still_fail_closed_when_errors_persist(fake_gh, monkeypatch):
    from scripts.ci import tiny_brain_pr_guard as guard

    monkeypatch.setenv("FAKE_GH_MODE", "always_error")
    with pytest.raises(subprocess.CalledProcessError):
        guard.read_api("repos/o/r/pulls/1")
    assert len(fake_gh()) == 1  # বাংলা: 403 transient নয় — retry নয়


def test_queue_default_still_retries_only_once(fake_gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_MODE", "transient2")
    with pytest.raises(subprocess.CalledProcessError):
        sync_pr_queue_labels._gh(["api", "repos/o/r"])
    assert len(fake_gh()) == 2


@pytest.mark.parametrize("args", [
    ["api", "--method", "PUT", "repos/o/r"],
    ["api", "--method=POST", "repos/o/r"],
    ["api", "-XPOST", "repos/o/r"],
    ["api", "-f", "field=value", "repos/o/r"],
    ["api", "-ffield=value", "repos/o/r"],
    ["api", "-Ffield=value", "repos/o/r"],
    ["api", "--field=field=value", "repos/o/r"],
    ["api", "--raw-field=field=value", "repos/o/r"],
    ["api", "--input=-", "repos/o/r"],
    ["api", "graphql"],
    ["api", "https://example.invalid/api/graphql?query=mutation"],
    ["issue", "edit", "1"],
])
def test_queue_never_retries_mutation(fake_gh, monkeypatch, args):
    monkeypatch.setenv("FAKE_GH_MODE", "transient")
    with pytest.raises(subprocess.CalledProcessError):
        sync_pr_queue_labels._gh(args)
    assert len(fake_gh()) == 1


def test_owner_json_input_empty_success_and_safe_error(fake_gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_RESULT", "")
    assert owner_approval.gh("-X", "POST", "repos/o/r/issues/1/labels", payload={"labels": ["a"]}) == {}
    assert fake_gh()[0]["args"] == ["api", "--include", "-X", "POST", "repos/o/r/issues/1/labels", "--input", "-"]
    assert json.loads(fake_gh()[0]["input"]) == {"labels": ["a"]}
    monkeypatch.setenv("FAKE_GH_MODE", "always_error")
    with pytest.raises(owner_approval.GitHubAPIError) as error:
        owner_approval.gh("repos/o/r/issues/1/labels")
    assert "403" in str(error.value) and "fixture-secret" not in str(error.value)
    assert owner_approval.gh("repos/o/r/issues/1/labels", check=False) is None


def test_tracker_requires_token_and_preserves_stdout(fake_gh, monkeypatch):
    monkeypatch.delenv("GH_TOKEN")
    with pytest.raises(RuntimeError, match="GH_TOKEN"):
        tracker_freshness._gh(["issue", "edit", "1"])
    assert fake_gh() == []
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-alternate")
    monkeypatch.setenv("FAKE_GH_RESULT", "ok\n")
    assert tracker_freshness._gh(["issue", "edit", "1"]) == "ok\n"
    assert fake_gh()[0]["args"] == ["issue", "edit", "1"]


def test_merge_scope_fallback_only_and_no_environment_mutation(fake_gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_MODE", "forbidden")
    monkeypatch.setenv("GH_FALLBACK_TOKEN", "fixture-fallback")
    monkeypatch.setenv("FAKE_GH_RESULT", " ok \n")
    assert merge_gate.Gateway().gh("api", "repos/o/r") == "ok"
    assert [row["token"] for row in fake_gh()] == ["fixture-primary", "fixture-fallback"]
    assert os.environ["GH_TOKEN"] == "fixture-primary"
    assert all(row["args"] == ["api", "repos/o/r"] for row in fake_gh())


def test_merge_non_scope_failure_and_injected_gateway_do_not_retry(fake_gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_MODE", "transient")
    monkeypatch.setenv("GH_FALLBACK_TOKEN", "fixture-fallback")
    with pytest.raises(RuntimeError):
        merge_gate.Gateway().gh("pr", "view", "10")
    assert len(fake_gh()) == 1
    assert fake_gh()[0]["args"] == ["pr", "view", "10", "--repo", merge_gate.REPO]
    assert merge_gate.Gateway(gh_fn=lambda *args: "injected").gh("api", "x") == "injected"
    assert len(fake_gh()) == 1


@pytest.mark.parametrize("script", ["merge_gate.py", "owner_approval.py", "sync_pr_queue_labels.py", "tracker_freshness.py"])
def test_standalone_cli_imports_without_pythonpath(tmp_path, script):
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    result = subprocess.run([sys.executable, str(ROOT / "scripts/ci" / script), "--help"],
                            env=env, cwd=tmp_path, text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr


def test_queue_auth_error_is_not_retried(fake_gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_MODE", "always_error")
    with pytest.raises(subprocess.CalledProcessError):
        sync_pr_queue_labels._gh(["api", "repos/o/r"])
    assert len(fake_gh()) == 1


def test_merge_same_fallback_token_does_not_retry(fake_gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_MODE", "forbidden")
    monkeypatch.setenv("GH_FALLBACK_TOKEN", "fixture-primary")
    with pytest.raises(RuntimeError):
        merge_gate.Gateway().gh("api", "repos/o/r")
    assert len(fake_gh()) == 1


def test_merge_fallback_failure_is_not_treated_as_success(fake_gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_MODE", "always_error")
    monkeypatch.setenv("GH_FALLBACK_TOKEN", "fixture-fallback")
    with pytest.raises(RuntimeError, match="primary\\+fallback"):
        merge_gate.Gateway().gh("api", "repos/o/r")
    assert [row["token"] for row in fake_gh()] == ["fixture-primary", "fixture-fallback"]


def test_queue_read_timeout_retries_once_but_write_timeout_does_not(monkeypatch):
    calls = []
    def timeout(*args, **kwargs):
        calls.append(args[0])
        raise subprocess.TimeoutExpired(args[0], 25)
    monkeypatch.setattr(gh_transport.subprocess, "check_output", timeout)
    monkeypatch.setattr(gh_transport.time, "sleep", lambda _: None)
    with pytest.raises(subprocess.TimeoutExpired):
        sync_pr_queue_labels._gh(["api", "repos/o/r"])
    assert len(calls) == 2
    calls.clear()
    with pytest.raises(subprocess.TimeoutExpired):
        sync_pr_queue_labels._gh(["api", "-X", "POST", "repos/o/r"])
    assert len(calls) == 1


def _fake_owner_run(outcomes):
    """বাংলা: owner_api-র subprocess.run কে scripted ফলাফল দেওয়া (retry-গণনা সহ)।"""
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        reply = outcomes[min(len(calls) - 1, len(outcomes) - 1)]
        if reply == "timeout":
            raise subprocess.TimeoutExpired(cmd, 60)
        return subprocess.CompletedProcess(cmd, reply[0], reply[1], reply[2])
    return calls, run


def test_owner_read_retries_one_transient_then_succeeds(monkeypatch):
    # বাংলা: ২০২৬-১২-১০ — Admin-approval precheck এক 502-তেই লাল হতো; এখন একবার রিট্রাই।
    calls, run = _fake_owner_run([(1, "", "gh: HTTP 503"), (0, '{"state": "open"}', "")])
    monkeypatch.setattr(gh_transport.subprocess, "run", run)
    monkeypatch.setattr(gh_transport.time, "sleep", lambda _: None)
    assert gh_transport.owner_api("repos/o/r/pulls/1") == {"state": "open"}
    assert len(calls) == 2


def test_owner_read_gives_up_after_two_retries_and_stays_fail_closed(monkeypatch):
    # বাংলা: owner_api সর্বোচ্চ ৩টি attempt (2s → 3s backoff) — তিনটিই 502 হলে
    # fail-closed: status জানা গেলেও (status=unknown) কোনো policy bypass নয়।
    calls, run = _fake_owner_run([(1, "", "gh: HTTP 502"), (1, "", "gh: HTTP 502")])
    monkeypatch.setattr(gh_transport.subprocess, "run", run)
    monkeypatch.setattr(gh_transport.time, "sleep", lambda _: None)
    with pytest.raises(owner_approval.GitHubAPIError) as error:
        gh_transport.owner_api("repos/o/r/pulls/1")
    assert len(calls) == 3 and "status=unknown" in str(error.value)
    assert gh_transport.owner_api("repos/o/r/pulls/1", check=False) is None


@pytest.mark.parametrize("stderr", ["gh: Not Found (HTTP 404)", "gh: Bad credentials (HTTP 401)",
                                    "gh: Resource not accessible (HTTP 403)"])
def test_owner_auth_and_policy_errors_are_never_retried(monkeypatch, stderr):
    # বাংলা: 4xx = নীতি/অনুমতির চূড়ান্ত উত্তর, ক্ষণস্থায়ী নয় — রিট্রাই করলে আসল কারণ ঢাকা পড়ে।
    calls, run = _fake_owner_run([(1, "", stderr)])
    monkeypatch.setattr(gh_transport.subprocess, "run", run)
    with pytest.raises(owner_approval.GitHubAPIError):
        gh_transport.owner_api("repos/o/r/pulls/1")
    assert len(calls) == 1


@pytest.mark.parametrize("args", [
    ("-X", "POST", "repos/o/r/issues/1/comments"),
    ("--method=PUT", "repos/o/r/pulls/1/merge"),
    ("repos/o/r/issues/1/labels", "--input", "-"),
    ("graphql",),
])
def test_owner_mutation_and_graphql_never_retry_timeout(monkeypatch, args):
    calls, run = _fake_owner_run(["timeout"])
    monkeypatch.setattr(gh_transport.subprocess, "run", run)
    monkeypatch.setattr(gh_transport.time, "sleep", lambda _: None)
    with pytest.raises(owner_approval.GitHubAPIError, match="timeout"):
        gh_transport.owner_api(*args)
    assert len(calls) == 1


@pytest.mark.parametrize("script", ["merge_gate.py", "owner_approval.py", "sync_pr_queue_labels.py", "tracker_freshness.py"])
def test_standalone_uses_sibling_not_hostile_pythonpath(tmp_path, script):
    hostile = tmp_path / "hostile"
    package = hostile / "scripts/ci"
    package.mkdir(parents=True)
    (package.parent / "__init__.py").touch()
    (package / "__init__.py").touch()
    (package / "gh_transport.py").write_text('raise RuntimeError("UNTRUSTED_GH_TRANSPORT_EXECUTED")\n')
    (hostile / "gh_transport.py").write_text('raise RuntimeError("UNTRUSTED_GH_TRANSPORT_EXECUTED")\n')
    env = {**os.environ, "PYTHONPATH": str(hostile)}
    result = subprocess.run([sys.executable, str(ROOT / "scripts/ci" / script), "--help"],
                            env=env, cwd=tmp_path, text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert "UNTRUSTED_GH_TRANSPORT_EXECUTED" not in result.stderr


# ── 204 বনাম 5xx: খালি body এক, অর্থ আলাদা (২০২৬-১২-১০) ─────────────────────

HTTP_204 = "HTTP/2.0 204 No Content\r\nContent-Length: 0\r\n\r\n"
HTTP_500 = "HTTP/2.0 500 Internal Server Error\r\nContent-Length: 0\r\n\r\n"
HTTP_200 = "HTTP/2.0 200 OK\r\nContent-Type: application/json\r\n\r\n{\"ok\": true}"
GH_EMPTY_NOISE = "unexpected end of JSON input"


def _stub(monkeypatch, results):
    calls = []
    def run(cmd, **kwargs):
        calls.append(cmd)
        rc, out, err = results[min(len(calls) - 1, len(results) - 1)]
        return subprocess.CompletedProcess(cmd, rc, out, err)
    monkeypatch.setattr(gh_transport.subprocess, "run", run)
    monkeypatch.setattr(gh_transport.time, "sleep", lambda _: None)
    return calls


def test_204_no_content_is_success_not_an_error(monkeypatch):
    """বাংলা: gh 204-তে exit 1 + খালি body দেয়; লেবেল-মোছা এতেই ভাঙত (`status=unknown`)।"""
    _stub(monkeypatch, [(1, HTTP_204, GH_EMPTY_NOISE)])
    assert gh_transport.owner_api("-X", "DELETE", "repos/o/r/issues/1/labels/x") == {}


def test_5xx_with_empty_body_is_never_read_as_success(monkeypatch):
    """বাংলা: 5xx-এর body-ও খালি — stderr দেখে সিদ্ধান্ত নিলে 500 কে 204 ভাবা যেত।"""
    calls = _stub(monkeypatch, [(1, HTTP_500, GH_EMPTY_NOISE)])
    with pytest.raises(owner_approval.GitHubAPIError) as error:
        gh_transport.owner_api("-X", "DELETE", "repos/o/r/issues/1/labels/x")
    assert "status=500" in str(error.value)
    assert len(calls) == 1  # mutation কখনো retry হয় না


def test_a_5xx_on_a_read_is_retried_until_giving_up_then_reported_with_status(monkeypatch):
    # বাংলা: ৩টি attempt পর্যন্ত retry (2s → 3s), তারপর status সহ fail-closed।
    calls = _stub(monkeypatch, [(1, HTTP_500, ""), (1, HTTP_500, "")])
    with pytest.raises(owner_approval.GitHubAPIError) as error:
        gh_transport.owner_api("repos/o/r/pulls/1")
    assert "status=500" in str(error.value) and len(calls) == 3


def test_headers_are_stripped_before_json_decode(monkeypatch):
    _stub(monkeypatch, [(0, HTTP_200, "")])
    assert gh_transport.owner_api("repos/o/r/pulls/1") == {"ok": True}
