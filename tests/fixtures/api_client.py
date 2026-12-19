"""Shared API test fixtures: the real core app, an httpx client and real signed JWT headers.

বাংলা মন্তব্য: history-squash-এ হারানো conftest চুক্তি ফেরানো — core/tests ও gateway/tests-এর
টেস্টগুলো `app`, `client`, `auth_headers`, `admin_auth_headers`, `operator_auth_headers` চায়,
কিন্তু ট্রিতে কোথাও সংজ্ঞায়িত ছিল না (core-এ শুধু `client`) → "fixture not found"।
এক জায়গায় (DRY) রাখা হলো; দুই conftest file-path দিয়ে লোড করে।
Header-গুলো আসল `/login`-এর issuer (core.api.routes.auth.create_access_token) দিয়ে সই করা —
তাই AuthMiddleware-এর আসল JWT পথ (iss/aud/exp/jti) যাচাই হয়, bypass নয়।
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import pytest_asyncio

QA_USER_EMAIL = "qa-user@supremeai.com"
QA_PASSWORD = "SecurePassword123!"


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

    # বাংলা: আসল /login-এর মতো `email` claim — /me এটাই ফেরত দেয়।
    token = create_access_token(
        {"sub": sub, "role": role, "email": sub, "tenant_id": "test_tenant"}
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return bearer_headers(QA_USER_EMAIL, "user")


@pytest.fixture
def operator_auth_headers() -> dict[str, str]:
    return bearer_headers("qa-operator@supremeai.com", "operator")


@pytest.fixture
def admin_auth_headers() -> dict[str, str]:
    """আসল admin portal (step-up) login-এর token — owner নীতি #1585: admin route শুধু এটাই নেয়।"""
    from core.api.routes.admin_auth import issue_admin_portal_token

    return {"Authorization": f"Bearer {issue_admin_portal_token('qa-admin@supremeai.com')}"}


@pytest.fixture
def no_auth_bypass(monkeypatch):
    """আসল auth-প্রত্যাখ্যান চুক্তি যাচাইয়ের জন্য টেস্ট-bypass বন্ধ (invalid/missing token → 401)।"""
    from core.config import settings

    monkeypatch.setattr(settings, "allow_test_auth_bypass", False, raising=False)


@pytest.fixture
def generate_test_emails():
    """প্রতি কলে নতুন, অনন্য QA ইমেইল (রেজিস্ট্রেশন-সংঘর্ষ নেই)।"""

    def _make() -> str:
        return f"qa-{uuid.uuid4().hex[:12]}@supremeai.com"

    return _make


@pytest.fixture
def sample_user_registration_data() -> dict[str, str]:
    """`auth_headers`-এর একই QA ইউজার — তাই /me-এর email এর সাথে মেলে।"""
    return {"username": QA_USER_EMAIL, "password": QA_PASSWORD, "name": "QA User"}


class _FakeSupabaseAuth:
    """In-memory Supabase Auth — আসল provider-চুক্তি (AuthApiError) অনুকরণ করে।

    বাংলা মন্তব্য: `sign_up`/`sign_in_with_password` MagicMock — টেস্ট চাইলে
    `.side_effect` বদলে provider-error অনুকরণ করতে পারে; ডিফল্ট আচরণ stateful:
    duplicate email → `user_already_exists`, ভুল পাসওয়ার্ড → `invalid_credentials`।
    """

    def __init__(self) -> None:
        self.users: dict[str, dict[str, str]] = {}
        self.sign_up = MagicMock(side_effect=self._sign_up)
        self.sign_in_with_password = MagicMock(side_effect=self._sign_in)

    @staticmethod
    def _error(message: str, status: int, code: str) -> Exception:
        from supabase_auth.errors import AuthApiError

        return AuthApiError(message, status, code)

    @staticmethod
    def _user(record: dict[str, str]) -> SimpleNamespace:
        return SimpleNamespace(id=record["id"], email=record["email"], app_metadata={})

    def _sign_up(self, credentials: dict[str, str]) -> SimpleNamespace:
        email = credentials["email"].lower()
        if len(credentials.get("password") or "") < 6:
            raise self._error("Password should be at least 6 characters", 422, "weak_password")
        if email in self.users:
            raise self._error("User already registered", 422, "user_already_exists")
        record = {"id": str(uuid.uuid4()), "email": email, "password": credentials["password"]}
        self.users[email] = record
        return SimpleNamespace(user=self._user(record), session=SimpleNamespace(access_token="fake"))

    def _sign_in(self, credentials: dict[str, str]) -> SimpleNamespace:
        record = self.users.get(credentials["email"].lower())
        if record is None or record["password"] != credentials.get("password"):
            raise self._error("Invalid login credentials", 400, "invalid_credentials")
        return SimpleNamespace(user=self._user(record), session=SimpleNamespace(access_token="fake"))


@pytest.fixture
def mock_supabase_db_client(monkeypatch):
    """`database.supabase_client.db.client`-এ fake Supabase বসায় (নেটওয়ার্ক নেই, prod ছোঁয় না)।"""
    import sys

    import core.api.routes.auth  # noqa: F401 — নিশ্চিত করে auth route লোড হয়েছে

    fake = SimpleNamespace(auth=_FakeSupabaseAuth())
    # বাংলা: `database.*` ও `core.database.*` দুই import-পথে আলাদা module object হতে পারে
    # (dual-import) — তাই লোড হওয়া প্রতিটি কপির `db`-তেই বসানো হয়, নইলে patch মিস করে।
    holders = ("database.supabase_client", "core.database.supabase_client")
    holders += ("api.routes.auth", "core.api.routes.auth")
    seen: set[int] = set()
    for name in holders:
        db = getattr(sys.modules.get(name), "db", None)
        if db is None or id(db) in seen:
            continue
        seen.add(id(db))
        monkeypatch.setattr(db, "client", fake)
        monkeypatch.setattr(db, "service_client", None)
        monkeypatch.setattr(db, "create_auth_client", lambda: fake)
        monkeypatch.setattr(db, "close_auth_client", lambda client: None)
    return fake
