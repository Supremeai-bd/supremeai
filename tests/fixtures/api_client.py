"""Shared API test fixtures: the real core app, an httpx client and real signed JWT headers.

বাংলা মন্তব্য: history-squash-এ হারানো conftest চুক্তি ফেরানো — core/tests ও gateway/tests-এর
টেস্টগুলো `app`, `client`, `auth_headers`, `admin_auth_headers`, `operator_auth_headers` চায়,
কিন্তু ট্রিতে কোথাও সংজ্ঞায়িত ছিল না (core-এ শুধু `client`) → "fixture not found"।
এক জায়গায় (DRY) রাখা হলো; দুই conftest file-path দিয়ে লোড করে।
Header-গুলো আসল `/login`-এর issuer (core.api.routes.auth.create_access_token) দিয়ে সই করা —
তাই AuthMiddleware-এর আসল JWT পথ (iss/aud/exp/jti) যাচাই হয়, bypass নয়।
"""
from __future__ import annotations

import pytest
import pytest_asyncio


@pytest.fixture
def app():
    """আসল core FastAPI app; টেস্ট-শেষে dependency_overrides পরিষ্কার (cross-test bleed বন্ধ)।"""
    from core.app import app as application

    yield application
    application.dependency_overrides.clear()


@pytest_asyncio.fixture
async def client(app):
    """আসল অ্যাপের উপর httpx AsyncClient (ASGITransport, lifespan ছাড়া)।"""
    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as http:
        yield http


def bearer_headers(sub: str, role: str) -> dict[str, str]:
    """আসল issuer দিয়ে সই করা access token-এর Authorization header।"""
    from core.api.routes.auth import create_access_token

    token = create_access_token({"sub": sub, "role": role, "tenant_id": "test_tenant"})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return bearer_headers("qa-user@supremeai.test", "user")


@pytest.fixture
def operator_auth_headers() -> dict[str, str]:
    return bearer_headers("qa-operator@supremeai.test", "operator")


@pytest.fixture
def admin_auth_headers() -> dict[str, str]:
    return bearer_headers("qa-admin@supremeai.test", "admin")


@pytest.fixture
def no_auth_bypass(monkeypatch):
    """আসল auth-প্রত্যাখ্যান চুক্তি যাচাইয়ের জন্য টেস্ট-bypass বন্ধ (invalid/missing token → 401)।"""
    from core.config import settings

    monkeypatch.setattr(settings, "allow_test_auth_bypass", False, raising=False)
