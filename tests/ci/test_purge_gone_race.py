"""বাংলা (P5): parallel janitor 404-race — অন্য run আগেই মুছে ফেলা run "error" নয়, `already_gone`।

main push-এর Log Cleanup ১৪-র ১২ বার লাল ছিল: recheck GET 404 পেত (PR lane/অন্য janitor আগেই মুছেছে)
আর সেটাকে error গুনে exit 1। এখন run-টি নিজেই 404 নিশ্চিত হলে তবেই gone; 403/network আগের মতোই error।
"""
from __future__ import annotations

import pytest

from test_purge_stale_workflow_runs import RELAY, _purge, _run, purge  # noqa: E402 — একই fixture/loader


def _http(code):
    return purge.urllib.error.HTTPError("https://api.github.com", code, "x", {}, None)


def test_run_already_deleted_by_a_parallel_janitor_is_not_an_error():
    """বাংলা (main push ১২/১৪ লাল): PR lane/অন্য run আগেই relay রান মুছলে recheck 404 — লক্ষ্য পূরণ।"""
    def vanished(*_):
        raise _http(404)
    rows = [_run(i, "failure", age_h=72 + i) for i in range(1, 12)]
    noise = [_run(50, "success", age_h=5, path=RELAY)]
    result = _purge("o/r", "t", runs_override=rows, noise_override=noise, validator=vanished,
                    gone_probe=lambda *_: True, deleter=lambda *_: pytest.fail("a vanished run was deleted"))
    assert result["errors"] == 0 and result["already_gone"] == 2
    assert result["deferred"] == 0 and result["deleted"] == result["noise_deleted"] == 0
    assert "gone=2 errors=0" in purge.format_notice(result)


def test_404_with_a_live_run_or_unknown_probe_is_still_an_error():
    def vanished(*_):
        raise _http(404)
    rows = [_run(i, "failure", age_h=72 + i) for i in range(1, 12)]
    result = _purge("o/r", "t", runs_override=rows, validator=vanished,
                    gone_probe=lambda *_: False, deleter=lambda *_: pytest.fail("unknown evidence deleted"))
    assert result["errors"] == 1 and result["already_gone"] == 0


def test_vanishing_between_archive_and_delete_is_not_an_error(monkeypatch):
    monkeypatch.setattr(purge.teldrive_upload, "is_configured", lambda: True)
    calls = {"n": 0}

    def flaky(repo, token, run):
        calls["n"] += 1
        if calls["n"] > 1:
            raise _http(404)
        return True
    rows = [_run(i, "failure", age_h=72 + i) for i in range(1, 12)]
    result = _purge("o/r", "t", runs_override=rows, validator=flaky, archive="teldrive",
                    archiver=lambda repo, token, doomed: {int(r["id"]) for r, _ in doomed},
                    gone_probe=lambda *_: True, deleter=lambda *_: pytest.fail("vanished run deleted"))
    assert result["errors"] == 0 and result["already_gone"] == 1 and result["deleted"] == 0


@pytest.mark.parametrize(("raised", "expected"), [(_http(404), True), (_http(403), False), (OSError("net"), False)])
def test_gone_probe_requires_a_positive_404_on_the_run_itself(monkeypatch, raised, expected):
    def get(repo, token, path):
        assert path == "actions/runs/7"
        raise raised
    monkeypatch.setattr(purge, "get_json", get)
    assert purge.run_gone("o/r", "t", {"id": 7}) is expected
    monkeypatch.setattr(purge, "get_json", lambda *a: {"id": 7})
    assert purge.run_gone("o/r", "t", {"id": 7}) is False


def test_relay_noise_vanishing_right_before_delete_is_not_an_error():
    seen: set[int] = set()

    def second_look_404(repo, token, run):
        if run["id"] in seen:
            raise _http(404)
        seen.add(run["id"])
        return True
    noise = [_run(50, "success", age_h=5, path=RELAY)]
    result = _purge("o/r", "t", runs_override=[], noise_override=noise, validator=second_look_404,
                    gone_probe=lambda *_: True, deleter=lambda *_: pytest.fail("vanished relay run deleted"))
    assert result["errors"] == 0 and result["already_gone"] == 1 and result["noise_deleted"] == 0
