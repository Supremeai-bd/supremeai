"""tests/ci/test_check_secret_parity.py — Infisical raw/standard secret-key parity guard (#1167).

Offline, deterministic: a fake fetcher stands in for the real Infisical API.
Never touches a real secret value -- only synthetic key names in fixtures.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

CI = Path(__file__).resolve().parents[2] / "scripts" / "ci"
sys.path.insert(0, str(CI))
import check_secret_parity as csp  # noqa: E402


def _fetcher(raw_keys: list[str], standard_keys: list[str]):
    calls: list[tuple[str, str]] = []

    def fetch(method: str, url: str, headers, body):
        calls.append((method, url))
        import json as _json

        if "universal-auth/login" in url:
            return 200, _json.dumps({"accessToken": "tok"}).encode()
        if url.split("?")[0].endswith("/api/v1/workspace"):
            return 200, _json.dumps({"workspaces": [{"id": "ws-1", "slug": "proj"}]}).encode()
        if "/api/v3/secrets/raw" in url:
            return 200, _json.dumps({"secrets": [{"secretKey": k} for k in raw_keys]}).encode()
        if "/api/v3/secrets" in url:
            return 200, _json.dumps({"secrets": [{"secretKey": k} for k in standard_keys]}).encode()
        return 404, b"{}"

    return fetch, calls


def test_self_test_passes():
    assert csp.self_test() == 0


def test_perfect_parity_reports_true():
    fetch, _ = _fetcher(["A", "B"], ["A", "B"])
    result = csp.check_parity(fetch, "cid", "secret", "proj", "prod")
    assert result == {"rawCount": 2, "standardCount": 2, "onlyInRaw": [], "onlyInStandard": [], "parity": True}


def test_known_vendor_bug_shape_reports_drift_not_parity():
    # The real-world #1167 shape: raw has everything, standard is empty
    # (known vendor blind-index bug, #434) -- parity must be False, never
    # silently reported as True.
    fetch, _ = _fetcher(["SMTP_PASS", "SUPABASE_KEY", "GITHUB_TOKEN"], [])
    result = csp.check_parity(fetch, "cid", "secret", "proj", "prod")
    assert result["rawCount"] == 3
    assert result["standardCount"] == 0
    assert result["onlyInRaw"] == ["GITHUB_TOKEN", "SMTP_PASS", "SUPABASE_KEY"]
    assert result["parity"] is False


def test_auth_failure_raises_not_silently_empty():
    def fetch(method, url, headers, body):
        return 401, b'{"message": "invalid client credentials"}'

    try:
        csp.check_parity(fetch, "bad", "bad", "proj", "prod")
        raise AssertionError("expected RuntimeError on auth failure")
    except RuntimeError as exc:
        assert "401" in str(exc)


def test_uuid_project_id_skips_workspace_lookup():
    fetch, calls = _fetcher(["A"], ["A"])
    csp.check_parity(fetch, "cid", "secret", "0a1b2c3d-0000-0000-0000-000000000000", "prod")
    assert not any("/api/v1/workspace" in u for _, u in calls)


def test_main_never_fails_without_credentials(monkeypatch, capsys):
    monkeypatch.delenv("INFISICAL_CLIENT_ID", raising=False)
    monkeypatch.delenv("INFISICAL_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("INFISICAL_PROJECT_ID", raising=False)
    monkeypatch.setattr(sys, "argv", ["check_secret_parity.py"])
    assert csp.main() == 0
    assert "honest skip" in capsys.readouterr().out


def test_main_never_fails_on_api_error(monkeypatch, capsys):
    monkeypatch.setenv("INFISICAL_CLIENT_ID", "cid")
    monkeypatch.setenv("INFISICAL_CLIENT_SECRET", "secret")
    monkeypatch.setenv("INFISICAL_PROJECT_ID", "proj")
    monkeypatch.setattr(sys, "argv", ["check_secret_parity.py"])
    monkeypatch.setattr(csp, "default_fetcher", lambda *a, **k: (500, b"boom"))
    assert csp.main() == 0
    assert "::warning::" in capsys.readouterr().out


# ── (#1423) প্ল্যাটফর্ম ইনভেন্টরি — শুধু নাম ────────────────────────────────

def _platform_fetcher(method, url, headers, body):
    """Synthetic platform APIs — fixtures carry NO secret values anywhere."""
    import json as _json
    if "/workers/scripts/supremeai-core-edge/settings" in url:
        return 200, _json.dumps({"result": {"bindings": [
            {"type": "secret_text", "name": "CF_WORKER_SECRET"},
            {"type": "plain_text", "name": "CF_PUBLIC_VAR"},
            {"type": "secret_text", "name": "CF_API_TOKEN"},
        ]}}).encode()
    if "/pages/projects/supremeai-studio" in url:
        return 200, _json.dumps({"result": {"deployment_configs": {
            "production": {"env_vars": {"CF_PAGES_KEY": {}}},
            "preview": {"env_vars": {"CF_PAGES_KEY": {}, "CF_PREVIEW_ONLY": {}}},
        }}}).encode()
    if "/v9/projects/prj-vercel/env" in url:
        return 200, _json.dumps({"envs": [
            {"key": "VERCEL_A", "target": ["production"]},
            {"key": "VERCEL_B", "target": ["production"]},
        ]}).encode()
    if "/v1/projects/ref-supabase/secrets" in url:
        return 200, _json.dumps([{"name": "SUPA_FN_A"}, {"name": "SUPA_FN_B"}]).encode()
    return 404, b"{}"


def test_cloudflare_names_only_worker_and_pages():
    cf = csp.list_cloudflare_secret_names(_platform_fetcher, "t", "acct", "supremeai-core-edge", "supremeai-studio")
    assert cf["worker"] == ["CF_API_TOKEN", "CF_WORKER_SECRET"]  # plain_text binding বাদ
    assert cf["pages"] == ["CF_PAGES_KEY", "CF_PREVIEW_ONLY"]
    assert all("value" not in k.lower() for k in cf["worker"] + cf["pages"])


def test_vercel_names_only_and_team_query():
    calls = []

    def fetch(method, url, headers, body):
        calls.append(url)
        return _platform_fetcher(method, url, headers, body)

    keys = csp.list_vercel_secret_names(fetch, "t", "prj-vercel", "team-9")
    assert keys == ["VERCEL_A", "VERCEL_B"]
    assert any("teamId=team-9" in u for u in calls)


def test_supabase_reads_name_field_only():
    keys = csp.list_supabase_secret_names(_platform_fetcher, "t", "ref-supabase")
    assert keys == ["SUPA_FN_A", "SUPA_FN_B"]


def test_platform_inventory_honest_skips_without_env(monkeypatch, capsys):
    for var in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "VERCEL_TOKEN",
                "VERCEL_PROJECT_ID", "SUPABASE_ACCESS_TOKEN", "SUPABASE_PROJECT_REF"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(sys, "argv", ["check_secret_parity.py", "--platforms", "cloudflare,vercel,supabase"])
    assert csp.main() == 0
    out = capsys.readouterr().out
    assert "honest skip" in out and "cloudflare" in out and "vercel" in out and "supabase" in out


def test_platform_inventory_never_fails_ci(monkeypatch, capsys):
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "t")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a")
    monkeypatch.setattr(sys, "argv", ["check_secret_parity.py", "--platforms", "cloudflare"])

    def exploding_fetcher(*a, **k):
        raise RuntimeError("network down drill")

    monkeypatch.setattr(csp, "default_fetcher", exploding_fetcher)
    assert csp.main() == 0
    assert "::warning::" in capsys.readouterr().out


def test_platform_inventory_500_is_honest_empty_not_failure(monkeypatch, capsys):
    """(#1423) HTTP 500 → খালি তালিকা প্রিন্ট (সত্য: কিছু পড়া গেল না), CI সবুজ।"""
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "t")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a")
    monkeypatch.setattr(sys, "argv", ["check_secret_parity.py", "--platforms", "cloudflare"])
    monkeypatch.setattr(csp, "default_fetcher", lambda *a, **k: (500, b"boom"))
    assert csp.main() == 0
    out = capsys.readouterr().out
    assert "-> []" in out and "::warning::" not in out
