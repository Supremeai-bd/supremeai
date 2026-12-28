"""send_alert endpoint resolution tests (audit Phase 1.3 — centralized config, 2026-12-28).

বাংলা: hardcoded DEFAULT_INGEST_URL এখন SSOT manifest থেকে derive হয় —
layered resolution (env > manifest > frozen default) এখানে প্রমাণ করা হয়।
"""

from __future__ import annotations

import json
from pathlib import Path

from ops.ops.send_alert import DEFAULT_INGEST_URL, resolve_ingest_url


def _manifest(tmp_path, gateway: str | None) -> object:
    doc: dict = {"version": "1.0.0"}
    if gateway is not None:
        doc["ssot_public_gateway"] = gateway
    path = tmp_path / "public_endpoints.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_env_override_wins(tmp_path):
    assert (
        resolve_ingest_url("https://alt.example.com/api/internal/alerts", _manifest(tmp_path, "https://ssot.example.com/api"))
        == "https://alt.example.com/api/internal/alerts"
    )


def test_manifest_ssot_derives_ingest_url(tmp_path):
    assert (
        resolve_ingest_url("", _manifest(tmp_path, "https://studio.example.com/api"))
        == "https://studio.example.com/api/internal/alerts"
    )


def test_manifest_trailing_slash_is_normalised(tmp_path):
    assert (
        resolve_ingest_url("", _manifest(tmp_path, "https://studio.example.com/api/"))
        == "https://studio.example.com/api/internal/alerts"
    )


def test_missing_manifest_falls_back_to_default(tmp_path):
    assert resolve_ingest_url("", tmp_path / "missing.json") == DEFAULT_INGEST_URL


def test_broken_manifest_falls_back_to_default(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("not-json{", encoding="utf-8")
    assert resolve_ingest_url("", path) == DEFAULT_INGEST_URL


def test_non_https_gateway_is_ignored(tmp_path):
    """http:// gateway SSOT-কে ingest হিসেবে নেওয়া হয় না (https enforcement)।"""
    assert resolve_ingest_url("", _manifest(tmp_path, "http://insecure.example.com/api")) == DEFAULT_INGEST_URL


def test_default_unchanged_for_deployed_studio():
    """frozen fallback আগের মানই — CI callers-এর আচরণ অপরিবর্তিত।"""
    assert DEFAULT_INGEST_URL == "https://supremeai-studio.pages.dev/api/internal/alerts"


# ── main() প্রবাহ (coverage floor বাড়াতে; সবই offline, কোনো network call নেই) ──

def _run_main(monkeypatch, argv, token="", ingest_url=""):
    """main() চালিয়ে stdout ফেরত দেয় — urlopen patch করা, বাস্তবে POST হয় না।"""
    import contextlib
    import io

    from ops.ops import send_alert as mod

    monkeypatch.setattr(mod, "MANIFEST_PATH", Path("/nonexistent/manifest.json"))
    monkeypatch.setenv("ALERT_INGEST_URL", ingest_url)
    if token:
        monkeypatch.setenv("SUPREMEAI_API_TOKEN", token)
    else:
        monkeypatch.delenv("SUPREMEAI_API_TOKEN", raising=False)
        monkeypatch.delenv("SUPREMEAI_API_KEY", raising=False)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = mod.main(argv)
    return rc, buf.getvalue()


def test_main_skips_without_token(monkeypatch):
    rc, out = _run_main(monkeypatch, ["--severity", "info", "--source", "x", "--title", "t"])
    assert rc == 0
    assert "skipping" in out


def test_main_sends_https_payload(monkeypatch):
    from ops.ops import send_alert as mod

    captured: dict = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        status = 200

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["auth"] = request.headers.get("Authorization")
        captured["data"] = json.loads(request.data.decode("utf-8"))
        return FakeResponse()

    monkeypatch.setenv("SUPREMEAI_API_TOKEN", "tok123")
    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    rc, out = _run_main(
        monkeypatch,
        ["--severity", "critical", "--source", "db-backup", "--title", "T", "--dedupe", "k1"],
        token="tok123",
    )
    assert rc == 0 and "HTTP 200" in out
    assert captured["url"] == DEFAULT_INGEST_URL  # manifest অনুপস্থিত → frozen default
    assert captured["auth"] == "Bearer tok123"
    assert captured["data"]["severity"] == "critical"
    assert captured["data"]["dedupeKey"] == "k1"


def test_main_refuses_http_url(monkeypatch):

    rc, out = _run_main(
        monkeypatch,
        ["--severity", "info", "--source", "x", "--title", "t"],
        token="tok123",
        ingest_url="http://insecure.example.com/alerts",
    )
    assert rc == 0 and "must be https" in out
