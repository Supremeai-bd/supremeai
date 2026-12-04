"""Admin routes tests for SupremeAI 2.0."""

import base64
import hashlib
import hmac
import os
import struct
import time
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient


class TestRemovedFirebaseHelpers:
    """বাংলা (#1580): Firebase admin-login helper-গুলো (trusted-browser key, mock-token gate,
    `_ensure_admin_authorized`) feature-সহ সরানো হয়েছে — সেগুলো যেন ফিরে না আসে তা পিন করা।"""

    @pytest.mark.parametrize(
        "name",
        [
            "_trusted_browser_key",
            "_mock_token_allowed",
            "_reject_mock_token",
            "_ensure_admin_authorized",
            "_issue_admin_jwt",
            "admin_firebase_login",
            "admin_firebase_totp_setup",
            "admin_firebase_totp_recover",
            "admin_firebase_totp_verify",
        ],
    )
    def test_helper_removed(self, name):
        import api.routes.admin_routes as ar

        assert not hasattr(ar, name)

    def test_check_totp_reexport_still_points_at_rbac_ssot(self):
        """`check_totp`/`verify_totp_code` backward-compatible re-export অটুট (cloud_sandbox ব্যবহার করে)।"""
        from api.routes.admin_routes import check_totp, verify_totp_code

        assert check_totp.__module__.endswith("security.authentication.rbac")
        assert verify_totp_code is check_totp


class TestVerifyTotpCode:
    """Tests for TOTP verification functions."""

    def test_verify_totp_code_valid(self):
        """বৈধ TOTP কোড ভেরিফিকেশন."""
        from api.routes.admin_routes import verify_totp_code

        secret = base64.b32encode(os.urandom(10)).decode("utf-8")

        current_time = int(time.time() // 30)
        msg = struct.pack(">Q", current_time)
        key = base64.b32decode(secret.upper())
        h = hmac.new(key, msg, hashlib.sha1).digest()
        o = h[19] & 15
        h_num = struct.unpack(">I", h[o : o + 4])[0] & 0x7FFFFFFF
        valid_otp = f"{h_num % 1000000:06d}"

        assert verify_totp_code(valid_otp, secret) is True

    def test_verify_totp_code_invalid(self):
        """অবৈধ TOTP কোড রিজেক্স করা হচ্ছে।"""
        from api.routes.admin_routes import verify_totp_code

        secret = base64.b32encode(os.urandom(10)).decode("utf-8")
        assert verify_totp_code("000000", secret) is False

    def test_check_totp_valid(self):
        """check_totp বৈধ কোড ভেরিফাই করে."""
        from api.routes.admin_routes import check_totp

        secret = base64.b32encode(os.urandom(10)).decode("utf-8")

        current_time = int(time.time() // 30)
        msg = struct.pack(">Q", current_time)
        key = base64.b32decode(secret.upper())
        h = hmac.new(key, msg, hashlib.sha1).digest()
        o = h[19] & 15
        h_num = struct.unpack(">I", h[o : o + 4])[0] & 0x7FFFFFFF
        valid_otp = f"{h_num % 1000000:06d}"

        assert check_totp(valid_otp, secret) is True

    def test_check_totp_invalid(self):
        """check_totp অবৈধ কোড রিজেক্স করে."""
        from api.routes.admin_routes import check_totp

        secret = base64.b32encode(os.urandom(10)).decode("utf-8")
        assert check_totp("123456", secret) is False

    def test_verify_totp_code_bad_secret(self):
        """খারাপ সিক্রেটে TOTP False রিটার্ন করে।"""
        from api.routes.admin_routes import verify_totp_code

        assert verify_totp_code("1234567", "not-valid-base32-!@#$") is False


class TestAdminRoutes:
    """Tests for admin FastAPI routes using TestClient."""

    @pytest.fixture
    def client(self):
        """TestClient with mocked dependencies and auth header."""
        from core.app import app as fastapi_app

        return TestClient(fastapi_app, headers={"Authorization": "Bearer test-admin-token"})

    def test_health(self, client):
        """Health endpoint."""
        response = client.get("/health")
        assert response.status_code in [200, 503]

    def test_actuator_health(self, client):
        """Actuator health check."""
        response = client.get("/health/aggregated")
        assert response.status_code == 200

    @pytest.mark.parametrize(
        "path",
        [
            "/api/admin/firebase-login",
            "/api/admin/firebase-totp-setup",
            "/api/admin/firebase-totp-recover",
            "/api/admin/firebase-totp-verify",
            "/api/v1/auth/totp/verify",
        ],
    )
    def test_removed_firebase_login_paths_not_mounted(self, path):
        """বাংলা (#1580): সরানো Firebase admin-login রুটগুলো পূর্ণ app-এ আর mounted নেই।"""
        from core.app import app as fastapi_app
        from gateway.tests.api._route_introspection import app_effective_routes

        mounted = {getattr(r, "path", None) for r in app_effective_routes(fastapi_app)}
        # বাংলা: vacuous-pass রোধ — একই router-এর জীবিত endpoint ও verify-2fa mounted থাকতেই হবে।
        assert "/admin/cloud-distribution" in mounted
        assert any(p and p.endswith("/auth/verify-2fa") for p in mounted)
        assert path not in mounted

    def test_cloud_distribution(self, client):
        """Cloud distribution endpoint."""
        with patch("api.routes.admin_routes.services") as mock_services:
            mock_provider = {"status": "active", "current_requests": 0}
            mock_services.parallel_router.PROVIDERS = {"provider1": mock_provider}
            mock_services.parallel_router.get_distribution_stats = MagicMock(return_value={})

            response = client.get("/admin/cloud-distribution")
            assert response.status_code == 200

    def test_free_tier_status(self, client):
        """Free tier status endpoint."""
        mock_tracker = MagicMock()
        mock_tracker.get_status.return_value = {"status": "active"}

        with patch("api.routes.admin_routes.services") as mock_services:
            mock_services.get_tracker = MagicMock(return_value=mock_tracker)
            with patch.dict(
                "sys.modules",
                {
                    "core.free_tier_tracker": MagicMock(
                        get_tracker=MagicMock(return_value=mock_tracker)
                    )
                },
            ):
                response = client.get("/admin/free-tier-status")
                assert response.status_code == 200

    def test_free_tier_provider_status_not_found(self, client):
        """অন tracked provider."""
        mock_tracker = MagicMock()
        mock_tracker.get_provider_status.return_value = None

        with patch.dict(
            "sys.modules",
            {"core.free_tier_tracker": MagicMock(get_tracker=MagicMock(return_value=mock_tracker))},
        ):
            response = client.get("/admin/free-tier-status/nonexistent")
            assert response.status_code == 404

    def test_free_tier_pause_provider(self, client):
        """Free tier pause provider endpoint."""
        mock_tracker = MagicMock()
        mock_tracker.mark_rate_limited.return_value = None

        with patch.dict(
            "sys.modules",
            {"core.free_tier_tracker": MagicMock(get_tracker=MagicMock(return_value=mock_tracker))},
        ):
            response = client.post("/admin/free-tier-pause/provider1")
            assert response.status_code == 200

    def test_free_tier_override_limits(self, client):
        """free tier override limits."""
        mock_tracker = MagicMock()
        mock_tracker.override_limits.return_value = None

        with patch.dict(
            "sys.modules",
            {"core.free_tier_tracker": MagicMock(get_tracker=MagicMock(return_value=mock_tracker))},
        ):
            response = client.post("/admin/free-tier-override/provider1", json={"limit": 100})
            assert response.status_code == 200

    def test_token_budget_stats(self, client):
        """Token budget stats endpoint."""
        mock_manager = MagicMock()
        mock_manager.get_stats.return_value = {"total": 1000}

        with patch.dict(
            "sys.modules",
            {
                "core.token_budget": MagicMock(
                    get_budget_manager=MagicMock(return_value=mock_manager)
                )
            },
        ):
            response = client.get("/admin/token-budget-stats")
            assert response.status_code == 200

    def test_gcp_health(self, client):
        """GCP health endpoint."""
        with patch("api.routes.admin_routes.services") as mock_services:
            mock_services.gcp_router.health_check.return_value = {"status": "ok"}
            mock_services.verification_queue.provider = "firestore"
            mock_services.gcp_pubsub_queue.provider = "pubsub"
            mock_services.cloud_function_client.get_config.return_value = {}

            response = client.get("/gcp/health")
            assert response.status_code == 200

    def test_gcp_verification_queue_stats(self, client):
        """GCP verification queue stats."""
        with patch("api.routes.admin_routes.services") as mock_services:
            mock_services.verification_queue.stats.return_value = {"total": 0}
            response = client.get("/gcp/verification-queue/stats")
            assert response.status_code == 200

    def test_gcp_pubsub_stats(self, client):
        """GCP pubsub stats."""
        with patch("api.routes.admin_routes.services") as mock_services:
            mock_services.gcp_pubsub_queue.stats.return_value = {"messages": 0}
            response = client.get("/gcp/pubsub/stats")
            assert response.status_code == 200

    def test_get_admin_rules(self, client):
        """Get admin rules endpoint."""
        with patch("api.routes.admin_routes.services") as mock_services:
            mock_services.rules_engine.rules = {"test": "rule"}
            response = client.get("/admin/rules")
            assert response.status_code == 200

    def test_post_admin_rules(self, client):
        """Post admin rules endpoint."""
        with patch("api.routes.admin_routes.services") as mock_services:
            mock_services.rules_engine.save_rules.return_value = True
            response = client.post("/admin/rules", json={"rules": {"new": "rule"}})
            assert response.status_code == 200

    def test_post_admin_rules_failure(self, client):
        """Post admin rules failure."""
        with patch("api.routes.admin_routes.services") as mock_services:
            mock_services.rules_engine.save_rules.return_value = False
            response = client.post("/admin/rules", json={"rules": {"new": "rule"}})
            assert response.status_code == 200

    def test_get_skills(self, client):
        """Skills endpoint."""
        response = client.get("/skills")
        assert response.status_code == 200


class TestGetCurrentAdminGuard:
    """Regression tests for get_current_admin() — previously referenced an
    undefined HTTP_403_FORBIDDEN name, so a non-admin request crashed with an
    unhandled NameError (-> 500) instead of a clean 403. See api/routes/admin_routes.py.
    """

    def test_non_admin_role_raises_403(self):
        """অ-এডমিন role হলে পরিষ্কার 403 HTTPException রেইজ হওয়া উচিত, NameError না।"""
        from api.routes.admin_routes import get_current_admin

        with pytest.raises(HTTPException) as exc_info:
            get_current_admin({"role": "user", "sub": "someone@example.com"})

        assert exc_info.value.status_code == 403
        assert "Admin access required" in exc_info.value.detail

    def test_missing_role_raises_403(self):
        """payload-এ role কী-ই না থাকলেও 403 হওয়া উচিত।"""
        from api.routes.admin_routes import get_current_admin

        with pytest.raises(HTTPException) as exc_info:
            get_current_admin({"sub": "someone@example.com"})

        assert exc_info.value.status_code == 403

    def test_admin_role_passes_through(self):
        """role == 'admin' হলে payload অপরিবর্তিত রিটার্ন হবে, কোনো exception ছাড়াই।"""
        from api.routes.admin_routes import get_current_admin

        payload = {"role": "admin", "sub": "admin@example.com"}
        result = get_current_admin(payload)
        assert result == payload


class TestVerify2FaAfterFirebaseRemoval:
    """বাংলা (#1580): `verify-2fa` এখন `check_totp` সরাসরি rbac SSOT থেকে নেয় (আগে সরানো
    admin_routes-এর Firebase মডিউলের মাধ্যমে)। আচরণ অপরিবর্তিত কিনা তা পিন করা।"""

    @staticmethod
    def _otp(secret: str) -> str:
        key = base64.b32decode(secret.upper())
        h = hmac.new(key, struct.pack(">Q", int(time.time() // 30)), hashlib.sha1).digest()
        o = h[19] & 15
        return f"{(struct.unpack('>I', h[o : o + 4])[0] & 0x7FFFFFFF) % 1000000:06d}"

    def _call(self, **kw):
        import asyncio

        from api.routes.auth import Verify2FaRequest, verify_2fa_endpoint

        return asyncio.run(verify_2fa_endpoint(Verify2FaRequest(**kw)))

    def test_valid_totp_code_verifies(self, monkeypatch):
        secret = base64.b32encode(os.urandom(10)).decode("utf-8")
        monkeypatch.setenv("SUPREMEAI_ADMIN_TOTP_SECRET", secret)
        res = self._call(token=self._otp(secret), trustFor7Days=False)
        assert res == {"verified": True, "trustedUntil": None, "method": "totp"}

    def test_wrong_totp_code_rejected_400(self, monkeypatch):
        secret = base64.b32encode(os.urandom(10)).decode("utf-8")
        monkeypatch.setenv("SUPREMEAI_ADMIN_TOTP_SECRET", secret)
        bad = f"{(int(self._otp(secret)) + 1) % 1000000:06d}"
        with pytest.raises(HTTPException) as exc:
            self._call(token=bad)
        assert exc.value.status_code == 400

    def test_missing_secret_fails_closed_503(self, monkeypatch):
        monkeypatch.delenv("SUPREMEAI_ADMIN_TOTP_SECRET", raising=False)
        with pytest.raises(HTTPException) as exc:
            self._call(token="123456")
        assert exc.value.status_code == 503

    @pytest.mark.parametrize("sig", ["x", "forged-signature", "A" * 512])
    def test_biometric_method_fails_closed_501_never_verified(self, monkeypatch, sig):
        """বাংলা (#1580, নিরাপত্তা): আগে যেকোনো non-empty signature-এ `verified: True` আসত (2FA bypass)।
        WebAuthn যাচাই না থাকায় এখন সবসময় 501 — বৈধ TOTP secret কনফিগার থাকলেও।"""
        monkeypatch.setenv("SUPREMEAI_ADMIN_TOTP_SECRET", base64.b32encode(os.urandom(10)).decode("utf-8"))
        with pytest.raises(HTTPException) as exc:
            self._call(method="biometric", biometricSignature=sig, trustFor7Days=True)
        assert exc.value.status_code == 501

    def test_biometric_method_via_http_never_returns_verified(self, monkeypatch):
        """পূর্ণ HTTP পথে (`/api/v1/auth/verify-2fa` ও `/api/auth/verify-2fa`) biometric → 501, body-তে verified নেই।"""
        from api.routes.auth import router as auth_router
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(auth_router, prefix="/api/v1")
        app.include_router(auth_router, prefix="/api")
        monkeypatch.setenv("SUPREMEAI_ADMIN_TOTP_SECRET", base64.b32encode(os.urandom(10)).decode("utf-8"))
        client = TestClient(app)
        for path in ("/api/v1/auth/verify-2fa", "/api/auth/verify-2fa"):
            res = client.post(path, json={"method": "biometric", "biometricSignature": "forged", "token": "123456"})
            assert res.status_code == 501, (path, res.text)
            assert res.json().get("verified") is not True
