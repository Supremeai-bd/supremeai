"""Live golden eval: auth failures fail closed (exit 4), outages stay warnings (exit 3).

বাংলা (owner 2026-12-26): SUPREME_EVAL_* secret সেট আছে, তাই auth/config ব্যর্থতা
silent green (exit 0) হতে পারবে না। infrastructure outage (5xx/timeout/429) আগের মতোই
warning — owner decision 2026-12-06।
"""

from __future__ import annotations

import importlib.util
import io
import urllib.error
import urllib.request
from pathlib import Path

import pytest

_RUNNER = Path(__file__).resolve().parents[2] / "ops" / "tooling" / "evals" / "golden" / "run_eval.py"


def _load_runner():
    spec = importlib.util.spec_from_file_location("golden_run_eval", _RUNNER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


run_eval = _load_runner()
ENDPOINT = "https://core.example/api/chat/get_completion"


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(ENDPOINT, code, "x", {}, io.BytesIO(b"secret-body"))


def _always_raise(code: int):
    calls: list[str] = []

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        raise _http_error(code)

    return fake_urlopen, calls


@pytest.fixture
def eval_creds(monkeypatch):
    monkeypatch.setenv("SUPREME_EVAL_EMAIL", "eval@example.com")
    monkeypatch.setenv("SUPREME_EVAL_PASSWORD", "pw")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


def test_login_rejected_is_auth_failure(monkeypatch, eval_creds):
    fake, _ = _always_raise(401)
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    with pytest.raises(run_eval.NotMeasured) as info:
        run_eval.mint_token(ENDPOINT, sleep=lambda _s: None)
    assert info.value.auth is True
    assert "HTTP 401" in str(info.value)
    assert "secret-body" not in str(info.value)


def test_login_server_error_is_infra_not_auth(monkeypatch, eval_creds):
    fake, calls = _always_raise(503)
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    with pytest.raises(run_eval.NotMeasured) as info:
        run_eval.mint_token(ENDPOINT, sleep=lambda _s: None)
    assert info.value.auth is False
    assert len(calls) == run_eval.HTTP_ATTEMPTS


def test_login_throttled_is_infra_not_auth(monkeypatch, eval_creds):
    fake, _ = _always_raise(429)
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    with pytest.raises(run_eval.NotMeasured) as info:
        run_eval.mint_token(ENDPOINT, sleep=lambda _s: None)
    assert info.value.auth is False


def test_login_without_token_is_auth_failure(monkeypatch, eval_creds):
    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _Resp(b"{}"))
    with pytest.raises(run_eval.NotMeasured) as info:
        run_eval.mint_token(ENDPOINT, sleep=lambda _s: None)
    assert info.value.auth is True


def test_endpoint_rejecting_token_is_auth_failure(monkeypatch):
    fake, _ = _always_raise(403)
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    with pytest.raises(run_eval.NotMeasured) as info:
        run_eval.http_call(ENDPOINT, "prompt", "sess", "tok", sleep=lambda _s: None)
    assert info.value.auth is True


def test_endpoint_outage_is_infra_not_auth(monkeypatch):
    fake, _ = _always_raise(502)
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    with pytest.raises(run_eval.NotMeasured) as info:
        run_eval.http_call(ENDPOINT, "prompt", "sess", "tok", sleep=lambda _s: None)
    assert info.value.auth is False


def test_auth_failure_exits_4_with_verdict(capsys):
    with pytest.raises(SystemExit) as exc:
        run_eval.not_measured("eval credentials rejected", auth=True)
    assert exc.value.code == run_eval.EXIT_AUTH_FAILED == 4
    out = capsys.readouterr()
    assert run_eval.VERDICT_AUTH_FAILED in out.out
    assert "AUTH FAILED" in out.err


def test_infra_outage_still_exits_3_with_not_measured(capsys):
    with pytest.raises(SystemExit) as exc:
        run_eval.not_measured("endpoint unavailable")
    assert exc.value.code == run_eval.EXIT_NOT_MEASURED == 3
    assert run_eval.VERDICT_NOT_MEASURED in capsys.readouterr().out


def test_documented_exit_codes_match_the_contract():
    doc = run_eval.__doc__ or ""
    assert "exit 3 = NOT MEASURED" in doc
    assert "exit 4 = AUTH FAILED" in doc
    assert "AUTH_FAILED" in doc
