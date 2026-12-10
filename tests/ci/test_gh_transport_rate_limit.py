"""GitHub secondary rate limit (403) on the owner lane — wait `Retry-After` once, never on a plain 403.

বাংলা (২০২৬-১২-১০, #2067 run 48624611503): Owner Review Hold-এর `POST labels` pool ও workflow দুই
token-এই 403 পেল, কয়েক মিনিট পরে একই hold সফল (#2065 19:25, #2067 19:32) — label/relay burst-এর
secondary rate limit। আগে এটাকে অনুমতি-403-এর মতোই চূড়ান্ত ধরা হতো (job লাল, `hold:ci-failed`, rank হারাল),
আর ত্রুটিতে কারণ ছিল না। প্রত্যাখ্যাত request কার্যকর হয় না, তাই একবার অপেক্ষা-সহ retry নিরাপদ।
"""

from __future__ import annotations

import json
import subprocess

import pytest

from scripts.ci import gh_transport, owner_approval

SECONDARY = ("HTTP/2.0 403 Forbidden\r\nRetry-After: 7\r\nContent-Type: application/json\r\n\r\n"
             '{"message": "You have exceeded a secondary rate limit. Please wait a few minutes before you try again."}')
SECONDARY_NO_HEADER = ("HTTP/2.0 403 Forbidden\r\nContent-Type: application/json\r\n\r\n"
                       '{"message": "You have exceeded a secondary rate limit."}')
PRIMARY = ("HTTP/2.0 403 Forbidden\r\nX-RateLimit-Remaining: 0\r\nX-RateLimit-Reset: {reset}\r\n\r\n"
           '{{"message": "API rate limit exceeded"}}')
TOO_MANY = "HTTP/2.0 429 Too Many Requests\r\nRetry-After: 3\r\n\r\n{}"
NO_PERMISSION = ("HTTP/2.0 403 Forbidden\r\nContent-Type: application/json\r\n\r\n"
                 '{"message": "Resource not accessible by integration"}')
CREATED = "HTTP/2.0 200 OK\r\nContent-Type: application/json\r\n\r\n[]"


def _stub(monkeypatch, replies):
    calls, sleeps = [], []

    def run(cmd, **kwargs):
        calls.append(cmd)
        rc, out = replies[min(len(calls) - 1, len(replies) - 1)]
        return subprocess.CompletedProcess(cmd, rc, out, "gh: HTTP error")
    monkeypatch.setattr(gh_transport.subprocess, "run", run)
    monkeypatch.setattr(gh_transport.time, "sleep", sleeps.append)
    return calls, sleeps


@pytest.mark.parametrize("args", [("-X", "POST", "repos/o/r/issues/1/labels"), ("repos/o/r/pulls/1",)])
def test_secondary_rate_limit_waits_retry_after_once_then_succeeds_even_for_a_write(monkeypatch, args):
    calls, sleeps = _stub(monkeypatch, [(1, SECONDARY), (0, CREATED)])
    assert gh_transport.owner_api(*args, payload={"labels": ["hold:owner-review"]}) == []
    assert len(calls) == 2 and sleeps == [7.0]


@pytest.mark.parametrize("reply,wait", [(SECONDARY_NO_HEADER, 60.0), (TOO_MANY, 3.0),
                                        (PRIMARY.format(reset=1_000_020), 20.0)])
def test_wait_comes_from_github_headers_or_the_documented_one_minute_default(reply, wait):
    status = gh_transport.http_status(reply)
    assert gh_transport.rate_limit_wait(reply, status, now=1_000_000) == wait


def test_rate_limit_persisting_is_reported_with_its_reason_after_a_single_retry(monkeypatch):
    calls, sleeps = _stub(monkeypatch, [(1, SECONDARY)])
    with pytest.raises(gh_transport.GitHubAPIError) as error:
        gh_transport.owner_api("-X", "POST", "repos/o/r/issues/1/labels", payload={"labels": ["x"]})
    assert str(error.value) == "GitHub API operation=POST:labels status=403 reason=rate_limited"
    assert len(calls) == 2 and sleeps == [7.0]


def test_a_long_primary_reset_is_not_slept_through(monkeypatch):
    far = PRIMARY.format(reset=int(gh_transport.time.time()) + 3600)
    calls, sleeps = _stub(monkeypatch, [(1, far)])
    with pytest.raises(gh_transport.GitHubAPIError, match="reason=rate_limited"):
        gh_transport.owner_api("repos/o/r/pulls/1")
    assert len(calls) == 1 and sleeps == []


def test_a_permission_403_is_never_retried_and_says_so(monkeypatch):
    calls, sleeps = _stub(monkeypatch, [(1, NO_PERMISSION)])
    with pytest.raises(gh_transport.GitHubAPIError) as error:
        gh_transport.owner_api("-X", "POST", "repos/o/r/issues/1/labels", payload={"labels": ["x"]})
    assert str(error.value).endswith("status=403 reason=token_lacks_permission")
    assert len(calls) == 1 and sleeps == []
    assert gh_transport.rate_limit_wait("HTTP/2.0 404 Not Found\r\n\r\n{}", 404) is None
    assert gh_transport.failure_reason(NO_PERMISSION.replace("403 Forbidden", "404 Not Found"), "", 404) == ""


def test_real_owner_hold_survives_the_19_16_secondary_limit(monkeypatch):
    """বাংলা: আসল owner_approval.hold() + আসল owner_api — শুধু gh subprocess নকল।"""
    labelled = []
    pr = {"state": "open", "number": 9, "labels": [{"name": "queue:rank-2"}], "user": {"login": "author"},
          "head": {"sha": "a" * 40}, "base": {"sha": "b" * 40}}

    def run(cmd, **kwargs):
        method = cmd[cmd.index("-X") + 1] if "-X" in cmd else "GET"
        endpoint = next(a for a in cmd[3:] if a.startswith("repos/"))
        if method == "POST" and endpoint.endswith("/labels"):
            labelled.append(json.loads(kwargs["input"]))
            body = SECONDARY if len(labelled) == 1 else CREATED
            return subprocess.CompletedProcess(cmd, 1 if len(labelled) == 1 else 0, body, "")
        if method == "GET" and endpoint == "repos/o/r/pulls/9":
            return subprocess.CompletedProcess(cmd, 0, "HTTP/2.0 200 OK\r\n\r\n" + json.dumps(pr), "")
        if method == "GET":  # বাংলা: reviews/comments — খালি; approver নেই → hold-ই হয়
            return subprocess.CompletedProcess(cmd, 0, "HTTP/2.0 200 OK\r\n\r\n[]", "")
        return subprocess.CompletedProcess(cmd, 0, "HTTP/2.0 200 OK\r\n\r\n{}", "")
    monkeypatch.setattr(gh_transport.subprocess, "run", run)
    monkeypatch.setattr(gh_transport.time, "sleep", lambda _: None)
    result = owner_approval.hold("o/r", 9, ["admin_owned_path"], do_bundle=False)
    assert result["held"] is True
    assert labelled == [{"labels": ["hold:owner-review"]}] * 2
