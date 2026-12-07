"""MCP Hub — ৪-স্তর role ladder + admin/supremeadmin ২য় স্তরের authentication।

Audit fix 2026-12-07 (`core/api/routes/mcp_hub.py`):

১. `ClientCreateBody.role` আগে `Literal["viewer","agent","admin"]` ছিল — DB CHECK
   চারটা role ডাকত (`supremeadmin` সহ), তাই admin-এর উপরের role mint-ই করা যেত না।
   ২. এই router শুধু verified JWT-এ গার্ডেড ছিল: যেকোনো logged-in user নিজের
   tenant-এ `admin` client বানিয়ে Tower থেকে admin authority নিতে পারত — অর্থাৎ
   admin/supremeadmin-এর ২য় স্তর পুরোপুরি বাইপাসযোগ্য ছিল।

এই টেস্ট সেই চুক্তি পিন করে (কোনো DB/network লাগে না):
   • ল্যাডার হুবহু viewer/agent/admin/supremeadmin — পাঁচ নয়, Aliases নেই;
   • privileged role ⇒ বৈধ TOTP ছাড়া कभीই অনুমোদিত নয়;
   • secret কনফিগার না থাকলে privileged mint fail-closed 503 (নীরব অনুমতি নয়);
   • agent/viewer-এ step-up লাগে না (কম frikshon);
   • audit row-তে কাঁচা টোকেন/TOTP কোড যায় না।
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import struct
import time
from typing import Any

import pytest

pytest.importorskip("fastapi")

from core.api.routes import mcp_hub  # noqa: E402

SECRET = "JBSWY3DPEHPK3PXP"  # ক্লাসিক Base32 টেস্ট-সিক্রেট


def _totp(secret: str = SECRET, *, at: float | None = None) -> str:
    """RFC 6238 / 30-second TOTP — বাস্তব `check_totp` যাচাই করবে এটাই।"""
    clean = secret.strip().upper()
    pad = len(clean) % 8
    if pad:
        clean += "=" * (8 - pad)
    key = base64.b32decode(clean)
    counter = int((at if at is not None else time.time()) // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[19] & 15
    num = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{num % 1000000:06d}"


@pytest.fixture(autouse=True)
def _clean_totp_env(monkeypatch):
    for name in mcp_hub.TOTP_SECRET_ENVS:
        monkeypatch.delenv(name, raising=False)
    yield


@pytest.fixture
def audit_sink(monkeypatch) -> list[dict[str, Any]]:
    """`audit_tool_call`-কে ইন-মেমোরি sink দিয়ে বদলে দিই (DB/ফাইল ছোঁয়া নয়)।"""
    rows: list[dict[str, Any]] = []

    def _capture(**kwargs):
        rows.append(kwargs)

    monkeypatch.setattr(mcp_hub, "audit_tool_call", _capture)
    return rows


# ── ১. role ladder ────────────────────────────────────────────────────────────
def test_role_ladder_is_exactly_four_tiers():
    assert mcp_hub.ROLE_LADDER == ("viewer", "agent", "admin", "supremeadmin")
    assert mcp_hub.PRIVILEGED_ROLES == frozenset({"admin", "supremeadmin"})


@pytest.mark.parametrize("role", ["viewer", "agent", "admin", "supremeadmin"])
def test_client_create_body_accepts_every_ladder_role(role):
    body = mcp_hub.ClientCreateBody(name="Agent X", role=role)
    assert body.role == role


@pytest.mark.parametrize("bad", ["superadmin", "godmode", "owner", ""])
def test_client_create_body_rejects_unknown_roles(bad):
    with pytest.raises(Exception):
        mcp_hub.ClientCreateBody(name="Agent X", role=bad)


@pytest.mark.parametrize("role", ["viewer", "agent"])
def test_update_body_accepts_non_privileged_roles(role):
    assert mcp_hub.ClientUpdateBody(role=role).role == role


# ── ২. privileged role-এ ২য় স্তর ────────────────────────────────────────────
def test_privileged_role_without_code_is_denied(monkeypatch, audit_sink):
    monkeypatch.setenv("SUPREMEAI_ADMIN_TOTP_SECRET", SECRET)
    with pytest.raises(mcp_hub.HTTPException) as exc:
        mcp_hub._require_privileged_step_up(
            "admin",
            step_up_code=None,
            actor="user@example.com",
            tenant_id="tenant_default",
            action="create_client",
        )
    assert exc.value.status_code == 403
    assert "step_up_required" in exc.value.detail
    assert audit_sink and audit_sink[0]["decision"] == "DENIED"
    assert audit_sink[0]["error"] == "invalid-or-missing-totp"


def test_privileged_role_with_wrong_code_is_denied(monkeypatch, audit_sink):
    monkeypatch.setenv("SUPREMEAI_ADMIN_TOTP_SECRET", SECRET)
    with pytest.raises(mcp_hub.HTTPException) as exc:
        mcp_hub._require_privileged_step_up(
            "supremeadmin",
            step_up_code="000000",
            actor="user@example.com",
            tenant_id="tenant_default",
            action="update_client_role",
        )
    assert exc.value.status_code == 403


def test_privileged_role_with_valid_code_passes(monkeypatch, audit_sink):
    monkeypatch.setenv("SUPREMEAI_ADMIN_TOTP_SECRET", SECRET)
    # কোনো exception নয় = অনুমোদিত; denial-এর কোনো audit row নেই
    mcp_hub._require_privileged_step_up(
        "admin",
        step_up_code=_totp(),
        actor="owner@example.com",
        tenant_id="tenant_default",
        action="create_client",
    )
    assert audit_sink == []


def test_tower_env_name_works_too(monkeypatch):
    """Tower-এর env নাম দিয়েও একই enforcement (এক SSOT, দুই deployment নাম)।"""
    monkeypatch.setenv("MCP_ADMIN_TOTP_SECRET", SECRET)
    mcp_hub._require_privileged_step_up(
        "supremeadmin",
        step_up_code=_totp(),
        actor="owner@example.com",
        tenant_id="tenant_default",
        action="create_client",
    )


def test_missing_secret_fails_closed_not_open(monkeypatch, audit_sink):
    """secret নেই ⇒ privileged mint বন্ধ (503)। আগে এখানে কোনো gate-ই ছিল না।"""
    with pytest.raises(mcp_hub.HTTPException) as exc:
        mcp_hub._require_privileged_step_up(
            "admin",
            step_up_code=_totp(),
            actor="user@example.com",
            tenant_id="tenant_default",
            action="create_client",
        )
    assert exc.value.status_code == 503
    assert "step_up_not_configured" in exc.value.detail
    assert audit_sink[0]["error"] == "step-up-not-configured"


# ── ৩. কম-friction পথ: agent/viewer-এ step-up নেই ──────────────────────────
@pytest.mark.parametrize("role", ["viewer", "agent", None])
def test_non_privileged_roles_need_no_code(role, audit_sink):
    # secret সেটই না — তবু viewer/agent mint কাজ করবে (blanket 2FA নয়)
    mcp_hub._require_privileged_step_up(
        role,
        step_up_code=None,
        actor="user@example.com",
        tenant_id="tenant_default",
        action="create_client",
    )
    assert audit_sink == []


# ── ৪. audit সততা: কাঁচা ক্রেডেনশিয়াল কখনো sink-এ যায় না ───────────────────
def test_audit_never_carries_raw_totp_or_token(monkeypatch, audit_sink):
    monkeypatch.setenv("SUPREMEAI_ADMIN_TOTP_SECRET", SECRET)
    code = _totp()
    with pytest.raises(mcp_hub.HTTPException):
        mcp_hub._require_privileged_step_up(
            "admin",
            step_up_code="111111",  # ভুল কোড
            actor="user@example.com",
            tenant_id="tenant_default",
            action="create_client",
            target_id="client_123",
        )
    serialized = repr(audit_sink)
    assert code not in serialized
    assert "111111" not in serialized
    assert audit_sink[0]["result_ref"] == "client_123"
    assert audit_sink[0]["hitl_required"] is True


def test_audit_requires_explicit_tenant():
    """tenant ছাড়া audit row তৈরি হয় না (MCP audit contract)।"""
    with pytest.raises(ValueError):
        mcp_hub._audit_role_mutation(
            action="create_client",
            actor="user@example.com",
            tenant_id="",
            target_id="client_123",
            role="admin",
            outcome="allowed",
        )
