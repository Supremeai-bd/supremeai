"""#1585 — admin dashboard route-এর step-up নীতি (owner সিদ্ধান্ত: শুধু admin portal token)।

বাংলা মন্তব্য: আগে `require_admin_token` audience ছাড়া decode করত আর admin portal token-এ
`iss`/`aud` ছিল না — ফলে AuthMiddleware ও dependency মিলে কোনো token-ই admin route-এ
ঢুকত না। এই টেস্ট আসল app + আসল AuthMiddleware (test-bypass বন্ধ) দিয়ে চুক্তি পিন করে:
portal token → 200, password-login admin → 403, সাধারণ ইউজার → 403,
refresh/legacy (aud-হীন) token → 401।
"""

from __future__ import annotations

import time
import uuid

import jwt
import pytest

ADMIN_PATH = "/api/v1/admin/stats"

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("no_auth_bypass")]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_admin_portal_token_is_accepted(client):
    from core.api.routes.admin_auth import issue_admin_portal_token

    resp = await client.get(ADMIN_PATH, headers=_bearer(issue_admin_portal_token("qa-admin")))
    assert resp.status_code == 200, resp.text


async def test_password_login_admin_token_requires_portal(client):
    from core.api.routes.auth import create_access_token

    token = create_access_token({"sub": "qa-admin", "role": "admin", "method": "supabase_auth"})
    resp = await client.get(ADMIN_PATH, headers=_bearer(token))
    assert resp.status_code == 403
    assert "portal" in resp.json()["detail"]


async def test_regular_user_gets_forbidden_not_unauthenticated(client):
    from core.api.routes.auth import create_access_token

    token = create_access_token({"sub": "qa-user", "role": "user"})
    resp = await client.get(ADMIN_PATH, headers=_bearer(token))
    assert resp.status_code == 403


async def test_refresh_token_is_rejected(client):
    from core.api.routes.auth import create_refresh_token

    token = create_refresh_token({"sub": "qa-admin", "role": "admin", "method": "admin_portal"})
    resp = await client.get(ADMIN_PATH, headers=_bearer(token))
    assert resp.status_code == 401


async def test_legacy_token_without_audience_is_rejected(client):
    from core.config import settings

    now = int(time.time())
    legacy = jwt.encode(
        {
            "sub": "x",
            "role": "admin",
            "method": "admin_portal",
            "iat": now,
            "exp": now + 600,
            "jti": uuid.uuid4().hex,
        },
        settings.jwt_secret,
        algorithm="HS256",
    )
    resp = await client.get(ADMIN_PATH, headers=_bearer(legacy))
    assert resp.status_code == 401


def test_portal_token_claims():
    from core.api.routes.admin_auth import ADMIN_PORTAL_METHOD, issue_admin_portal_token
    from core.config import settings
    from core.security import JWT_AUDIENCE, JWT_ISSUER

    claims = jwt.decode(
        issue_admin_portal_token("qa-admin"),
        settings.jwt_secret,
        algorithms=["HS256"],
        audience=JWT_AUDIENCE,
        issuer=JWT_ISSUER,
    )
    assert claims["role"] == "admin"
    assert claims["method"] == ADMIN_PORTAL_METHOD
    assert claims["type"] == "access"
    assert claims["jti"]
