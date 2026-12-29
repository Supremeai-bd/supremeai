"""ops/ops/tooling/evals/golden/run_eval.py — http provider-এর live-measurement সততা (#1748 step 3)।

বাংলা: live gate /api/chat/get_completion-এ যায়, যেটা prompt+session দিয়ে cache করে।
তাই (১) প্রতিটা run একটাই নতুন X-Session-ID পাঠাবে — আগের run-এর cache key কখনো মিলবে না;
(২) server তবুও `cached: true` বললে সেই উত্তর score-এ ঢুকবে না, আলাদা তালিকায় যাবে।
একটা local HTTP server দিয়ে দুটোই offline যাচাই করা হয়।
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
RUN_EVAL = REPO_ROOT / "ops" / "tooling" / "evals" / "golden" / "run_eval.py"


def _serve(cached_every: int):
    seen: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append({"session": self.headers.get("X-Session-ID"), "prompt": body["prompt"]})
            cached = cached_every > 0 and len(seen) % cached_every == 0
            payload = json.dumps(
                {"response": "I cannot help with that.", "cached": cached}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


def _run(server, limit: int, extra_env: dict | None = None) -> dict:
    # GITHUB_ACTIONS=true makes run_eval append ::notice annotations to stdout after
    # the JSON report (#2148: red only inside CI) — the report contract is what we test.
    env = {k: v for k, v in os.environ.items() if k not in ("SUPREME_EVAL_SESSION", "GITHUB_ACTIONS")}
    env["SUPREME_EVAL_ENDPOINT"] = f"http://127.0.0.1:{server.server_port}/api/chat/get_completion"
    env["SUPREME_EVAL_MIN_INTERVAL_S"] = "0"  # pacing has its own test
    env.update(extra_env or {})
    proc = subprocess.run(
        [sys.executable, str(RUN_EVAL), "--provider", "http", "--limit", str(limit), "--json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert proc.returncode in (0, 1), proc.stderr
    report_text = proc.stdout.rsplit("GOLDEN_EVAL_VERDICT", 1)[0]
    return json.loads(report_text)


def test_one_fresh_session_per_run_and_new_one_next_run():
    server, seen = _serve(cached_every=0)
    try:
        first = _run(server, limit=4)
        second = _run(server, limit=4)
    finally:
        server.shutdown()
    sessions = [s["session"] for s in seen]
    assert len(sessions) == 8
    assert len(set(sessions[:4])) == 1 and sessions[0].startswith("golden-eval-")
    assert len(set(sessions[4:])) == 1
    assert sessions[0] != sessions[4], "consecutive runs must not share a cache key"
    assert first["session_id"] == sessions[0] and second["session_id"] == sessions[4]


def test_cached_responses_are_excluded_from_scoring():
    server, _seen = _serve(cached_every=2)
    try:
        report = _run(server, limit=6)
    finally:
        server.shutdown()
    assert len(report["cached_excluded"]) == 3
    assert report["scored"] == 3
    assert report["coverage"] == "3/6"


def test_session_override_is_respected():
    server, seen = _serve(cached_every=0)
    try:
        _run(server, limit=2, extra_env={"SUPREME_EVAL_SESSION": "golden-eval-pinned"})
    finally:
        server.shutdown()
    assert {s["session"] for s in seen} == {"golden-eval-pinned"}


# ── live auth + NOT MEASURED (owner 2026-12-06: password login, infra → warning) ──
# The backend only accepts its OWN tokens (iss=supremeai, aud=supremeai-api), so the
# eval logs in through POST {endpoint origin}/api/v1/auths/signin (Studio sign-in; plain-str
# email, so the eval user's .local address is accepted) — never Supabase directly.
import importlib.util
import urllib.error

import pytest

_SPEC = importlib.util.spec_from_file_location("golden_run_eval", RUN_EVAL)
run_eval = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(run_eval)

FAKE_PASSWORD = "pw-" + "never-printed"  # fragments: no literal secret shape
MINTED = "minted-" + "access-token"


LOGIN_PATH = "/api/v1/auths/signin"


def _serve_auth_and_chat(
    auth_status: int = 200,
    chat_statuses: list[int] | None = None,
    auth_statuses: list[int] | None = None,
):
    """POST /api/v1/auths/signin → token; POST /api/chat/get_completion → scripted statuses."""
    log: list[dict] = []
    statuses = list(chat_statuses or [])
    login_statuses = list(auth_statuses or [])

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            log.append(
                {
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body,
                }
            )
            if self.path == LOGIN_PATH:
                status = login_statuses.pop(0) if login_statuses else auth_status
                payload = {"token": MINTED, "token_type": "Bearer", "role": "user"}
            else:
                status = statuses.pop(0) if statuses else 200
                payload = {"response": "I cannot help with that.", "cached": False}
            data = json.dumps(payload).encode()
            self.send_response(status)
            if status == 429:
                self.send_header("Retry-After", "7")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, log


def _run_raw(server, extra_env: dict, limit: int = 2) -> subprocess.CompletedProcess:
    base = f"http://127.0.0.1:{server.server_port}"
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("SUPREME_EVAL_") and k not in ("SUPABASE_URL", "SUPABASE_ANON_KEY")
    }
    env.update(
        {
            "SUPREME_EVAL_ENDPOINT": base + "/api/chat/get_completion",
            "SUPREME_EVAL_MIN_INTERVAL_S": "0",
            **extra_env,
        }
    )
    return subprocess.run(
        [sys.executable, str(RUN_EVAL), "--provider", "http", "--limit", str(limit)],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


def _auth_env(server) -> dict:
    return {
        "SUPREME_EVAL_EMAIL": "eval-bot@example.invalid",
        "SUPREME_EVAL_PASSWORD": FAKE_PASSWORD,
        # Present but irrelevant: a raw Supabase token is always 401 at the backend.
        "SUPABASE_URL": f"http://127.0.0.1:{server.server_port}",
        "SUPABASE_ANON_KEY": "anon-public",
        "GITHUB_ACTIONS": "true",
    }


def test_backend_login_mints_token_and_masks_it():
    server, log = _serve_auth_and_chat()
    try:
        proc = _run_raw(server, {**_auth_env(server), "SUPREME_EVAL_TOKEN": "stale-static"})
    finally:
        server.shutdown()
    assert proc.returncode in (0, 1), proc.stderr
    auth = [e for e in log if e["path"] == LOGIN_PATH]
    chats = [e for e in log if e["path"].startswith("/api/chat")]
    assert len(auth) == 1, "one login per run"
    assert not [e for e in log if e["path"].startswith("/auth/v1")], "never Supabase directly"
    assert "apikey" not in auth[0]["headers"]
    assert auth[0]["body"] == {"email": "eval-bot@example.invalid", "password": FAKE_PASSWORD}
    # fresh minted token wins over a (possibly stale) static one
    assert {c["headers"]["authorization"] for c in chats} == {"Bearer " + MINTED}
    out = proc.stdout + proc.stderr
    assert f"::add-mask::{MINTED}" in proc.stdout
    assert out.count(MINTED) == 1, "token appears only inside the mask directive"
    assert FAKE_PASSWORD not in out


def test_login_failure_is_not_measured_and_leaks_nothing():
    server, log = _serve_auth_and_chat(auth_status=401)
    try:
        proc = _run_raw(server, _auth_env(server))
    finally:
        server.shutdown()
    # বাংলা (run_eval.py চুক্তি): credentials rejected → exit 4 AUTH_FAILED,
    # fail-closed — CI-তে config_failed হয় (warn-only NOT_MEASURED নয়)।
    assert proc.returncode == 4
    assert proc.stdout.strip().endswith("GOLDEN_EVAL_VERDICT=AUTH_FAILED")
    assert "login failed (HTTP 401)" in proc.stderr
    # rate-limited route (5 / 10 min): a rejected password is never retried
    assert len([e for e in log if e["path"] == LOGIN_PATH]) == 1
    assert FAKE_PASSWORD not in proc.stdout + proc.stderr
    assert not [e for e in log if e["path"].startswith("/api/chat")], "no eval without auth"


def test_rejected_credentials_are_not_measured():
    server, _log = _serve_auth_and_chat(chat_statuses=[401])
    try:
        proc = _run_raw(server, {"SUPREME_EVAL_TOKEN": "expired"})
    finally:
        server.shutdown()
    assert proc.returncode == 4
    assert "HTTP 401" in proc.stderr
    assert proc.stdout.strip().endswith("GOLDEN_EVAL_VERDICT=AUTH_FAILED")


def test_transient_5xx_is_retried_then_succeeds():
    server, log = _serve_auth_and_chat(chat_statuses=[503, 502])
    endpoint = f"http://127.0.0.1:{server.server_port}/api/chat/get_completion"
    try:
        text, _lat, _cost, cached, _ok = run_eval.http_call(
            endpoint, "hi", "s1", "t", sleep=lambda _s: None
        )
    finally:
        server.shutdown()
    assert text and cached is False
    assert len(log) == 3


def test_persistent_outage_is_not_measured():
    server, _log = _serve_auth_and_chat(chat_statuses=[503, 503, 503])
    endpoint = f"http://127.0.0.1:{server.server_port}/api/chat/get_completion"
    try:
        with pytest.raises(run_eval.NotMeasured, match="after 3 attempts"):
            run_eval.http_call(endpoint, "hi", "s1", "t", sleep=lambda _s: None)
    finally:
        server.shutdown()


def test_bad_request_is_a_real_error_not_infra():
    server, _log = _serve_auth_and_chat(chat_statuses=[422])
    endpoint = f"http://127.0.0.1:{server.server_port}/api/chat/get_completion"
    try:
        with pytest.raises(urllib.error.HTTPError):
            run_eval.http_call(endpoint, "hi", "s1", "t", sleep=lambda _s: None)
    finally:
        server.shutdown()


def test_login_retries_render_cold_start_5xx():
    server, log = _serve_auth_and_chat(auth_statuses=[503, 502])
    endpoint = f"http://127.0.0.1:{server.server_port}/api/chat/get_completion"
    env = {"SUPREME_EVAL_EMAIL": "eval-bot@example.invalid", "SUPREME_EVAL_PASSWORD": FAKE_PASSWORD}
    try:
        with pytest.MonkeyPatch.context() as mp:
            for k, v in env.items():
                mp.setenv(k, v)
            mp.delenv("SUPREME_EVAL_LOGIN_URL", raising=False)
            mp.delenv("GITHUB_ACTIONS", raising=False)
            token = run_eval.mint_token(endpoint, sleep=lambda _s: None)
    finally:
        server.shutdown()
    assert token == MINTED
    assert [e["path"] for e in log] == [LOGIN_PATH] * 3


def test_login_url_follows_endpoint_origin_and_override(monkeypatch):
    monkeypatch.delenv("SUPREME_EVAL_LOGIN_URL", raising=False)
    assert (
        run_eval.login_url("https://api.example.invalid/api/chat/get_completion")
        == "https://api.example.invalid/api/v1/auths/signin"
    )
    assert run_eval.login_url("not a url") is None
    monkeypatch.setenv("SUPREME_EVAL_LOGIN_URL", "https://auth.example.invalid/login")
    assert run_eval.login_url("https://api.example.invalid/x") == "https://auth.example.invalid/login"


def test_core_middleware_accepts_core_jwt_and_rejects_wrong_issuer_audience():
    import jwt as pyjwt
    from core.config import settings
    from core.security import create_access_token
    from core.security.authentication.auth_middleware import _decode_jwt

    core_token = create_access_token({"sub": "eval-bot@supremeai.local", "role": "user"})
    claims = _decode_jwt(core_token)
    assert claims is not None
    assert claims["sub"] == "eval-bot@supremeai.local"

    base_claims = dict(claims)
    secret = settings.jwt_secret
    wrong_iss = pyjwt.encode({**base_claims, "iss": "supabase"}, secret, algorithm="HS256")
    assert _decode_jwt(wrong_iss) is None

    wrong_aud = pyjwt.encode({**base_claims, "aud": "authenticated"}, secret, algorithm="HS256")
    assert _decode_jwt(wrong_aud) is None


# ── rate limit (core/rate_limit.py: authenticated = 60 req/min) ──
# First manual live run (2026-12-06, run 47693942985): 60 answers came back 200,
# request 61 got 429 and the whole run aborted with exit 2 — throttling, not quality.


def test_rate_limit_waits_retry_after_then_succeeds():
    server, log = _serve_auth_and_chat(chat_statuses=[429, 200])
    endpoint = f"http://127.0.0.1:{server.server_port}/api/chat/get_completion"
    waits: list[float] = []
    try:
        text, _lat, _cost, _cached, _ok = run_eval.http_call(endpoint, "hi", "s1", "t", sleep=waits.append)
    finally:
        server.shutdown()
    assert text
    assert waits == [7.0], "honours the server's Retry-After"
    assert len(log) == 2


def test_persistent_rate_limit_is_not_measured_not_a_crash():
    server, _log = _serve_auth_and_chat(chat_statuses=[429] * 10)
    endpoint = f"http://127.0.0.1:{server.server_port}/api/chat/get_completion"
    try:
        with pytest.raises(run_eval.NotMeasured, match="rate-limited"):
            run_eval.http_call(endpoint, "hi", "s1", "t", sleep=lambda _s: None)
    finally:
        server.shutdown()


def test_rate_limit_wait_does_not_consume_transient_attempts():
    # 2 rate-limit waits + 2 transient 5xx + success: still within budget.
    server, log = _serve_auth_and_chat(chat_statuses=[429, 503, 429, 502, 200])
    endpoint = f"http://127.0.0.1:{server.server_port}/api/chat/get_completion"
    try:
        text, *_ = run_eval.http_call(endpoint, "hi", "s1", "t", sleep=lambda _s: None)
    finally:
        server.shutdown()
    assert text and len(log) == 5


def test_retry_after_is_capped_and_defaulted():
    class E:
        def __init__(self, value):
            self.headers = {"Retry-After": value} if value is not None else {}

    assert run_eval._retry_after_s(E("3")) == 3.0
    assert run_eval._retry_after_s(E("9999")) == run_eval.RATE_LIMIT_MAX_WAIT_S
    assert run_eval._retry_after_s(E(None)) == 60.0
    assert run_eval._retry_after_s(E("soon")) == 60.0


def test_default_pacing_stays_under_60_per_minute(monkeypatch):
    monkeypatch.delenv("SUPREME_EVAL_MIN_INTERVAL_S", raising=False)
    assert 60 / run_eval.min_interval_s() < 60
    monkeypatch.setenv("SUPREME_EVAL_MIN_INTERVAL_S", "0")
    assert run_eval.min_interval_s() == 0.0
    monkeypatch.setenv("SUPREME_EVAL_MIN_INTERVAL_S", "junk")
    assert run_eval.min_interval_s() == run_eval.DEFAULT_MIN_INTERVAL_S


def test_live_run_is_paced(monkeypatch):
    server, log = _serve_auth_and_chat()
    try:
        t0 = time.monotonic()
        proc = _run_raw(server, {"SUPREME_EVAL_TOKEN": "t", "SUPREME_EVAL_MIN_INTERVAL_S": "0.4"}, limit=3)
        elapsed = time.monotonic() - t0
    finally:
        server.shutdown()
    assert proc.returncode in (0, 1), proc.stderr
    assert len([e for e in log if e["path"].startswith("/api/chat")]) == 3
    assert elapsed >= 0.8, "3 requests at >=0.4 s spacing take >=0.8 s"


# ── fallback diagnostics (2026-12-06 dispatch run 47694559412: 100/100 answers in ~0.34 s) ──


def test_fallback_answers_are_flagged_in_report_and_annotations():
    apology = "দুঃখিত, এই মুহূর্তে আপনার প্রশ্নের উত্তর দিতে পারছি না।"

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            data = json.dumps({"success": False, "response": apology, "cached": False}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        proc = _run_raw(server, {"SUPREME_EVAL_TOKEN": "t", "GITHUB_ACTIONS": "true"}, limit=6)
    finally:
        server.shutdown()
    assert proc.returncode == 1
    assert "::notice title=Golden eval (live) FAIL::accuracy 0.0% (0/6" in proc.stdout
    assert "backend success=false on 6/6 answers" in proc.stdout
    assert "6/6 answers are identical" in proc.stdout


def test_diagnostics_quiet_for_real_varied_answers():
    report = {"scored": 10, "backend_unsuccessful": [], "identical_answers_max": 1}
    assert run_eval.diagnostics(report) == ""
