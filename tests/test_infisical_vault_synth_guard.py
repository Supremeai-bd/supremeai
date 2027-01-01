"""Infisical vault-hygiene guard checks (#3247) — ops/maintenance synth script.

Pure classification helpers + main() integration with injected probes. The
load-bearing invariant: findings may name keys/hosts but a secret VALUE must
never reach stdout, even on failure paths.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "ops" / "maintenance" / "check_infisical_vault_synth.py"
_SPEC = importlib.util.spec_from_file_location("_infisical_vault_synth_under_test", _SCRIPT)
synth = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(synth)

_DEAD_TOKEN = "ghp_DEADSYNTHETICVALUE0123456789abcd"
_SHARED_VALUE = "shared-synthetic-value-do-not-print"
_REPO_TOKEN = "gho_REPOSYNTHETICVALUE0123456789abcde"


# ── pure helpers ─────────────────────────────────────────────────────────────


def test_secret_value_map_handles_raw_listing_shapes():
    values = synth.secret_value_map(
        [
            {"secretKey": "A_KEY", "secretValue": "va"},
            {"key": "B_KEY", "value": "vb"},
            {"secretKey": "EMPTY_KEY", "secretValue": None},
            {"secretValue": "orphan"},
            "not-a-dict",
        ]
    )
    assert values == {"A_KEY": "va", "B_KEY": "vb", "EMPTY_KEY": ""}
    assert synth.secret_value_map("not a list") == {}


def test_github_token_key_names_selects_only_github_credentials():
    values = {
        "GITHUB_TOKEN": "x",
        "GH_TOKEN": "x",
        "GITHUB_PAT": "x",
        "GITHUB_FINE_GRAINED_PAT": "x",
        "GH_REPO": "owner/repo",
        "NEON_PAT": "x",
        "SOME_TOKEN": "x",
    }
    assert synth.github_token_key_names(values) == [
        "GH_TOKEN",
        "GITHUB_FINE_GRAINED_PAT",
        "GITHUB_PAT",
        "GITHUB_TOKEN",
    ]


def test_classify_github_status_only_401_is_dead():
    assert synth.classify_github_status(200) == "valid"
    assert synth.classify_github_status(204) == "valid"
    assert synth.classify_github_status(401) == "invalid"
    assert synth.classify_github_status(403) == "unknown"
    assert synth.classify_github_status(500) == "unknown"
    assert synth.classify_github_status(None) == "unknown"


def test_find_localhost_url_keys_only_flags_url_keys():
    values = {
        "FRONTEND_URL": "http://localhost:3000",
        "BACKEND_URL": "http://127.0.0.1:8787",
        "SUPABASE_URL": "https://db.example.supabase.co",
        "LOCAL_NOTE": "http://localhost:9000",  # not a URL key — ignored
    }
    assert synth.find_localhost_url_keys(values) == ["BACKEND_URL", "FRONTEND_URL"]


def test_find_shared_credential_groups_only_curated_purpose_keys():
    values = {
        "ADMIN_PASSWORD": _SHARED_VALUE,
        "MCP_API_KEY": _SHARED_VALUE,
        "TOWER_AUTH_TOKEN": "unique-value",
        "UNRELATED_KEY": _SHARED_VALUE,
    }
    assert synth.find_shared_credential_groups(values) == [
        ["ADMIN_PASSWORD", "MCP_API_KEY"]
    ]
    assert synth.find_shared_credential_groups({"ADMIN_PASSWORD": ""}) == []


def test_gh_repo_token_shape_detection():
    assert synth.is_token_shaped(_REPO_TOKEN)
    assert synth.is_token_shaped(_DEAD_TOKEN)
    assert not synth.is_token_shaped("Supremeai-bd/supremeai")
    assert not synth.is_token_shaped("")


def test_render_origins_dedupes_and_ignores_non_render():
    values = {
        "BACKEND_URL": "https://supremeai-primary-node-5xso.onrender.com",
        "VITE_API_URL": "https://supremeai-primary-node-5xso.onrender.com/api",
        "API_URL": "https://supremeai-api-ulw0.onrender.com",
        "SUPABASE_URL": "https://db.example.supabase.co",
        "RENDER_NAME": "supremeai-primary-node-5xso.onrender.com",  # not a URL key
    }
    assert synth.render_origins(values) == [
        (
            "https://supremeai-api-ulw0.onrender.com",
            ["API_URL"],
        ),
        (
            "https://supremeai-primary-node-5xso.onrender.com",
            ["BACKEND_URL", "VITE_API_URL"],
        ),
    ]


def test_is_suspended_render_header_case_insensitive():
    assert synth.is_suspended_render({"X-Render-Routing": "suspend"})
    assert synth.is_suspended_render({"x-render-routing": " Suspend "})
    assert not synth.is_suspended_render({"x-render-routing": "proxy"})
    assert not synth.is_suspended_render({})


# ── main() integration (injected login/fetch/probes) ─────────────────────────


def _listing():
    return [
        {"secretKey": "SUPABASE_URL", "secretValue": "https://db.example.supabase.co"},
        {"secretKey": "SUPABASE_SERVICE_ROLE_KEY", "secretValue": "sb-synthetic-service-key"},
        {"secretKey": "GITHUB_TOKEN", "secretValue": _DEAD_TOKEN},
        {"secretKey": "FRONTEND_URL", "secretValue": "http://localhost:3000"},
        {"secretKey": "GH_REPO", "secretValue": _REPO_TOKEN},
        {"secretKey": "ADMIN_PASSWORD", "secretValue": _SHARED_VALUE},
        {"secretKey": "MCP_API_KEY", "secretValue": _SHARED_VALUE},
        {
            "secretKey": "BACKEND_URL",
            "secretValue": "https://supremeai-primary-node-5xso.onrender.com",
        },
    ]


def _fake_get_json_factory(listing):
    def _get_json(url, token):
        if "/api/v1/secrets?" in url:
            return 404, {}
        if "secrets/raw?" in url:
            return 200, {"secrets": listing}
        if "/secrets/raw/" in url:
            key = url.split("/secrets/raw/", 1)[1].split("?", 1)[0]
            return 200, {"secret": {"secretValue": f"value-for-{key}"}}
        raise AssertionError(f"unexpected url {url}")

    return _get_json


@pytest.fixture
def _synth_env(monkeypatch):
    monkeypatch.setenv("INFISICAL_CLIENT_ID", "cid")
    monkeypatch.setenv("INFISICAL_CLIENT_SECRET", "csec")
    monkeypatch.setenv("INFISICAL_PROJECT_ID", "wid")
    monkeypatch.setattr(synth, "MIN_EXPECTED_SECRETS", 1)
    monkeypatch.setattr(synth, "_login", lambda: "token")


def test_main_fails_on_hygiene_findings_without_leaking_values(_synth_env, monkeypatch, capsys):
    monkeypatch.setattr(synth, "_get_json", _fake_get_json_factory(_listing()))
    monkeypatch.setattr(synth, "_probe_github_token", lambda value: 401)
    monkeypatch.setattr(
        synth,
        "_probe_render_origin",
        lambda origin: (503, {"x-render-routing": "suspend"}),
    )

    assert synth.main() == 1

    out = capsys.readouterr().out
    assert "GITHUB_TOKEN is dead" in out
    assert "GH_REPO holds a GitHub token value" in out
    assert "FRONTEND_URL points at localhost" in out
    assert "ADMIN_PASSWORD, MCP_API_KEY" in out
    assert "suspended Render service" in out
    for leaked in (_DEAD_TOKEN, _SHARED_VALUE, _REPO_TOKEN):
        assert leaked not in out


def test_main_passes_when_hygiene_clean(_synth_env, monkeypatch, capsys):
    listing = [
        {"secretKey": "SUPABASE_URL", "secretValue": "https://db.example.supabase.co"},
        {"secretKey": "SUPABASE_SERVICE_ROLE_KEY", "secretValue": "sb-synthetic-service-key"},
        {"secretKey": "GITHUB_TOKEN", "secretValue": "ghp_LIVESYNTHETICVALUE0123456789abcde"},
        {"secretKey": "GH_REPO", "secretValue": "Supremeai-bd/supremeai"},
        {"secretKey": "FRONTEND_URL", "secretValue": "https://supremeai-studio.pages.dev"},
        {"secretKey": "ADMIN_PASSWORD", "secretValue": "admin-unique-value"},
        {"secretKey": "MCP_API_KEY", "secretValue": "mcp-unique-value"},
        {
            "secretKey": "BACKEND_URL",
            "secretValue": "https://supremeai-api-ulw0.onrender.com",
        },
    ]
    monkeypatch.setattr(synth, "_get_json", _fake_get_json_factory(listing))
    monkeypatch.setattr(synth, "_probe_github_token", lambda value: 200)
    monkeypatch.setattr(
        synth,
        "_probe_render_origin",
        lambda origin: (404, {"x-render-routing": "proxy"}),
    )

    assert synth.main() == 0
    out = capsys.readouterr().out
    assert "GitHub credential GITHUB_TOKEN accepted" in out
    assert "sb-synthetic-service-key" not in out
