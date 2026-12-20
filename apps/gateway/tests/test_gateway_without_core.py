"""Gateway admin routes behave honestly in the real container layout (no `core`).

বাংলা মন্তব্য: `gateway/Dockerfile` শুধু `gateway/` কপি করে। আগে কয়েকটি admin
রুট ফাংশনের ভেতরে `from core... import` করত → প্রোডাকশনে ModuleNotFoundError →
500। এখন: `/api/admin/control-plane/overview` gateway-মিরর থেকে কমিট দেয়, আর
core-only সারফেস সৎ 503 দেয়। `core` ইমপোর্ট এখানে জোর করে ব্লক করা হয় যাতে
CI (যেখানে core আছে) কন্টেইনারের আচরণ যাচাই করে।
"""

from __future__ import annotations

import asyncio
import builtins
import importlib

import pytest
from fastapi import HTTPException

from gateway.service import frontend_compat as fc


@pytest.fixture
def no_core(monkeypatch):
    real_import = builtins.__import__
    real_import_module = importlib.import_module

    def _blocked(name, *args, **kwargs):
        if name == "core" or name.startswith("core."):
            raise ModuleNotFoundError(f"No module named {name!r}")
        return real_import(name, *args, **kwargs)

    def _blocked_module(name, package=None):
        if name == "core" or name.startswith("core."):
            raise ModuleNotFoundError(f"No module named {name!r}")
        return real_import_module(name, package)

    monkeypatch.setattr(builtins, "__import__", _blocked)
    monkeypatch.setattr(importlib, "import_module", _blocked_module)


def test_control_plane_overview_works_without_core(no_core, monkeypatch):
    monkeypatch.setenv("RENDER_GIT_COMMIT", "f" * 40)
    text = str(asyncio.run(fc.cp_overview()))
    assert "'sha': 'fffffff'" in text and "'provenanceMissing': False" in text


def test_control_plane_overview_unknown_commit_is_honest(no_core, monkeypatch):
    from gateway.service import release_info

    for key in release_info.COMMIT_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    text = str(asyncio.run(fc.cp_overview()))
    assert "'sha': 'unknown'" in text and "'provenanceMissing': True" in text


@pytest.mark.parametrize(
    "route",
    ["fe_admin_operational_configs", "fe_admin_api_key_vault_status", "fe_admin_web_learning_policy", "fe_admin_ai_routing"],
)
def test_core_only_admin_surfaces_return_honest_503(no_core, route):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(getattr(fc, route)())
    assert exc.value.status_code == 503


def test_infisical_sync_no_longer_fakes_success():
    with pytest.raises(HTTPException) as exc:
        asyncio.run(fc.fe_admin_infisical_sync())
    assert exc.value.status_code == 501
