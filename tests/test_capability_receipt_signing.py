"""Capability-receipt signing + read-back verification (issue #2165 / #2374).

বাংলা: এজেন্ট রসিদ এখন ক্রিপ্টোগ্রাফিকভাবে সিল করা যায় যাতে Core/Edge/Gateway
আলাদা লেয়ারে তা read-back করে যাচাই করতে পারে — ট্যাম্পার/ভুল-সিক্রেট/ভুল-tenant/
মেয়াদোত্তীর্ণ (timeout) সবই ধরা পড়ে। এটি capability_receipts-এর সততা-শব্দভাণ্ডারের
উপর অ্যাডিটিভ; স্বাক্ষর ছাড়া আগের আচরণ অপরিবর্তিত।

মডিউলটি সরাসরি ফাইল থেকে লোড করা হয়েছে কারণ ``core.agents`` প্যাকেজের ``__init__``
চেইনে পূর্ববর্তী ভাঙা ইম্পোর্ট আছে (churn_prophet → অ-অস্তিত্ব ``agents`` প্যাকেজ);
সেই ভাঙা চেইন এই বিচ্ছিন্ন ইউনিট টেস্টে বাধা দেয় না।
"""

from __future__ import annotations

import importlib.util
import pathlib

import pytest

# Load the module directly (bypasses the broken core.agents package __init__ chain).
_MODULE_PATH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "apps"
    / "core"
    / "agents"
    / "framework"
    / "capability_receipts.py"
)
_spec = importlib.util.spec_from_file_location("capability_receipts_iso", _MODULE_PATH)
receipts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(receipts)

SECRET = "test-signing-secret-do-not-use-in-prod"
TENANT = "tenant-acme"


def _good_receipt():
    return receipts.make_receipt("web_browse", "completed", executor="edge", evidence="verifier:browse")


class TestSignAndReadBack:
    def test_sign_then_verify_roundtrip_returns_inner_receipt(self):
        env = receipts.sign_receipt(_good_receipt(), SECRET, tenant=TENANT)
        assert set(env) == {"v", "receipt", "tenant", "iat", "exp", "nonce", "sig"}
        assert env["v"] == 1
        assert env["tenant"] == TENANT
        assert env["exp"] > env["iat"]
        assert len(env["nonce"]) >= 16
        assert env["sig"] and len(env["sig"]) == 64  # sha256 hex
        back = receipts.verify_receipt_signature(env, SECRET, expected_tenant=TENANT)
        assert back == _good_receipt()

    def test_verify_without_tenant_check_still_works(self):
        env = receipts.sign_receipt(_good_receipt(), SECRET)
        assert receipts.verify_receipt_signature(env, SECRET) == _good_receipt()


class TestNegativeCases:
    def test_tampered_receipt_is_rejected(self):
        env = receipts.sign_receipt(_good_receipt(), SECRET, tenant=TENANT)
        env["receipt"] = {**env["receipt"], "status": "blocked"}  # silent edit
        with pytest.raises(receipts.ReceiptSignatureError):
            receipts.verify_receipt_signature(env, SECRET, expected_tenant=TENANT)

    def test_wrong_secret_is_rejected(self):
        env = receipts.sign_receipt(_good_receipt(), SECRET, tenant=TENANT)
        with pytest.raises(receipts.ReceiptSignatureError):
            receipts.verify_receipt_signature(env, "wrong-secret", expected_tenant=TENANT)

    def test_tenant_mismatch_is_rejected(self):
        env = receipts.sign_receipt(_good_receipt(), SECRET, tenant=TENANT)
        with pytest.raises(receipts.ReceiptSignatureError):
            receipts.verify_receipt_signature(env, SECRET, expected_tenant="other-tenant")

    def test_missing_field_is_rejected(self):
        env = receipts.sign_receipt(_good_receipt(), SECRET, tenant=TENANT)
        del env["nonce"]
        with pytest.raises(receipts.ReceiptSignatureError):
            receipts.verify_receipt_signature(env, SECRET, expected_tenant=TENANT)

    def test_unsupported_version_is_rejected(self):
        env = receipts.sign_receipt(_good_receipt(), SECRET, tenant=TENANT)
        env = {**env, "v": 99}
        with pytest.raises(receipts.ReceiptSignatureError):
            receipts.verify_receipt_signature(env, SECRET, expected_tenant=TENANT)


class TestTimeout:
    def test_expired_envelope_is_rejected(self):
        iat = 1_000_000
        env = receipts.sign_receipt(
            _good_receipt(), SECRET, tenant=TENANT, ttl_seconds=60, issued_at=iat
        )
        with pytest.raises(receipts.ReceiptSignatureError):
            receipts.verify_receipt_signature(
                env, SECRET, expected_tenant=TENANT, now=iat + 61
            )

    def test_within_ttl_is_accepted(self):
        iat = 1_000_000
        env = receipts.sign_receipt(
            _good_receipt(), SECRET, tenant=TENANT, ttl_seconds=60, issued_at=iat
        )
        assert receipts.verify_receipt_signature(
            env, SECRET, expected_tenant=TENANT, now=iat + 59
        ) == _good_receipt()

    def test_future_issued_is_rejected_without_skew(self):
        iat = 2_000_000
        env = receipts.sign_receipt(_good_receipt(), SECRET, tenant=TENANT, issued_at=iat)
        with pytest.raises(receipts.ReceiptSignatureError):
            receipts.verify_receipt_signature(
                env, SECRET, expected_tenant=TENANT, now=iat - 1
            )

    def test_future_issued_allowed_within_skew(self):
        iat = 2_000_000
        env = receipts.sign_receipt(_good_receipt(), SECRET, tenant=TENANT, issued_at=iat)
        assert receipts.verify_receipt_signature(
            env, SECRET, expected_tenant=TENANT, now=iat - 5, max_skew_seconds=10
        ) == _good_receipt()


class TestSigningSafety:
    def test_empty_secret_is_rejected(self):
        with pytest.raises(ValueError):
            receipts.sign_receipt(_good_receipt(), "", tenant=TENANT)

    def test_invalid_receipt_is_not_sealed(self):
        bad = {"capability": "x", "executor": "edge", "stage": "executed", "status": "partial"}
        with pytest.raises(ValueError):
            receipts.sign_receipt(bad, SECRET, tenant=TENANT)

    def test_nonce_is_unique_across_calls(self):
        a = receipts.sign_receipt(_good_receipt(), SECRET, tenant=TENANT)
        b = receipts.sign_receipt(_good_receipt(), SECRET, tenant=TENANT)
        assert a["nonce"] != b["nonce"]
