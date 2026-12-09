"""Gateway `/release` mirror ⇔ core SSOT parity (#1050 follow-up).

বাংলা মন্তব্য: gateway ইমেজে (`gateway/Dockerfile`) core নেই, তাই
`cp_overview`-এর `from core.release_info import ...` প্রোডাকশনে 500 দিত।
gateway এখন `gateway/service/release_info.py` মিরর ব্যবহার করে — এই টেস্ট
নিশ্চিত করে মিরর আর core SSOT কখনো আলাদা হয় না (একই কী-ক্রম, একই সৎ ফলব্যাক)।
"""

from __future__ import annotations

import pytest

from core import release_info as core_ri
from gateway.service import release_info as gw_ri


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in (*core_ri.COMMIT_ENV_KEYS, *gw_ri.SERVICE_ENV_KEYS, *gw_ri.ENVIRONMENT_ENV_KEYS, *gw_ri.BUILD_ENV_KEYS):
        monkeypatch.delenv(key, raising=False)


def test_commit_env_order_is_identical():
    assert gw_ri.COMMIT_ENV_KEYS == core_ri.COMMIT_ENV_KEYS


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"APP_COMMIT": "a" * 40, "COMMIT_SHA": "b" * 40},
        {"RENDER_GIT_COMMIT": "unknown", "GITHUB_SHA": "c" * 40},
        {"RENDER_GIT_COMMIT": "  " + "d" * 40 + "  "},
        {"RENDER_GIT_COMMIT": "UNKNOWN"},
    ],
)
def test_resolve_commit_matches_core(monkeypatch, env):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert gw_ri.resolve_commit() == core_ri.resolve_commit()


def test_payload_leading_keys_and_values_match_core(monkeypatch):
    monkeypatch.setenv("RENDER_GIT_COMMIT", "e" * 40)
    monkeypatch.setenv("RENDER_SERVICE_NAME", "svc")
    monkeypatch.setenv("ENV", "staging")
    monkeypatch.setenv("RENDER_DEPLOY_ID", "dep-1")
    core_payload = core_ri.build_release_payload()
    gw_payload = gw_ri.build_release_payload(started_at="2026-01-01T00:00:00Z")
    assert list(gw_payload) == list(core_payload)[:5]
    for key in ("service", "environment", "commit", "build_id"):
        assert gw_payload[key] == core_payload[key]


def test_gateway_defaults_are_honest():
    payload = gw_ri.build_release_payload(started_at="t")
    assert payload["commit"] == "" and payload["build_id"] == ""
    assert payload["service"] == "supremeai-api"
