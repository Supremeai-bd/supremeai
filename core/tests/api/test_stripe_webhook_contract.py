"""বাংলা: pinned Stripe SDK/signature→actual HTTP→temporary wallet/ledger; live payment নয়।"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from core.security.authentication.auth_middleware import AuthMiddleware
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from api.routes import billing_api as billing

SECRET = "whsec_offline_contract_fixture"
PATH = "/api/billing/webhook/stripe"


def payment(**changes):
    obj = {
        "object": "payment_intent",
        "id": "pi_fixture",
        "amount_received": 1001,
        "currency": "usd",
        "metadata": {"user_id": "fixture-user"},
    }
    obj.update(changes)
    return {
        "id": "evt_fixture",
        "object": "event",
        "type": "payment_intent.succeeded",
        "data": {"object": obj},
    }


def encoded(event):
    return json.dumps(event, separators=(",", ":")).encode()


def signature(raw, *, timestamp=None, secret=SECRET):
    timestamp = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(
        secret.encode(), str(timestamp).encode() + b"." + raw, hashlib.sha256
    ).hexdigest()
    return f"t={timestamp},v1={digest}"


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(billing, "STRIPE_WEBHOOK_SECRET", SecretStr(SECRET))
    monkeypatch.setattr(billing.settings, "allow_test_auth_bypass", False)
    monkeypatch.setenv("ALLOW_TEST_AUTH_BYPASS", "false")
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'billing.sqlite'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def session_dependency():
        async with sessions() as session:
            yield session

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: billing.UserWallet.__table__.create(c))
            await conn.run_sync(lambda c: billing.TransactionLedgerEntry.__table__.create(c))
        async with sessions.begin() as session:
            session.add(billing.UserWallet(user_id="fixture-user", balance_usd=Decimal("5.000000")))

    async def read():
        async with sessions() as session:
            balance = await session.scalar(
                select(billing.UserWallet.balance_usd).where(
                    billing.UserWallet.user_id == "fixture-user"
                )
            )
            entries = (await session.scalars(select(billing.TransactionLedgerEntry))).all()
            return balance, [(e.transaction_id, e.user_id, e.amount_usd) for e in entries]

    app = FastAPI()
    app.include_router(billing.router)
    app.add_middleware(AuthMiddleware)
    # বাংলা: কেবল storage session injection; signature/public-path/auth decision override নয়।
    app.dependency_overrides[billing.get_db_session] = session_dependency
    with TestClient(app) as client:
        client.portal.call(setup)
        try:
            yield SimpleNamespace(
                client=client, sessions=sessions, snapshot=lambda: client.portal.call(read), app=app
            )
        finally:
            client.portal.call(engine.dispose)


def send(ledger, event, **kwargs):
    raw = encoded(event)
    return ledger.client.post(
        PATH, content=raw, headers={"Stripe-Signature": signature(raw, **kwargs)}
    )


def test_verified_sdk_event_credits_exact_usd_and_replay_is_idempotent(ledger):
    event = payment()
    response = send(ledger, event)
    assert response.status_code == 200
    assert response.json() == {"status": "success"}
    assert ledger.snapshot() == (
        Decimal("15.010000"),
        [("pi_fixture", "fixture-user", Decimal("10.010000"))],
    )
    # বাংলা: provider event-id বদলালেও payment-intent id একই → একবারই credit।
    event["id"] = "evt_redelivery"
    replay = send(ledger, event)
    assert replay.status_code == 200
    assert replay.json()["status"] == "processed"
    assert ledger.snapshot() == (
        Decimal("15.010000"),
        [("pi_fixture", "fixture-user", Decimal("10.010000"))],
    )


@pytest.mark.parametrize("amount", [1, 29, 101, 100001])
def test_integer_minor_units_never_use_binary_float(ledger, amount):
    assert send(ledger, payment(amount_received=amount)).status_code == 200
    balance, entries = ledger.snapshot()
    expected = Decimal(amount) / Decimal(100)
    assert balance == Decimal(5) + expected
    assert entries[0][2] == expected


@pytest.mark.parametrize("amount", [0, -1, True, False, "100", 1.5, None, [], {}])
def test_invalid_amount_never_changes_wallet_or_ledger(ledger, amount):
    assert send(ledger, payment(amount_received=amount)).status_code == 400
    assert ledger.snapshot() == (Decimal("5.000000"), [])


@pytest.mark.parametrize("currency", ["bdt", "eur", "jpy", "USD", "", None, []])
def test_only_verified_usd_minor_units_can_credit_usd_wallet(ledger, currency):
    assert send(ledger, payment(currency=currency)).status_code == 400
    assert ledger.snapshot() == (Decimal("5.000000"), [])


@pytest.mark.parametrize("field", ["id", "currency", "amount_received"])
def test_required_provider_fields_missing_is_bad_request_not_500(ledger, field):
    event = payment()
    del event["data"]["object"][field]
    assert send(ledger, event).status_code == 400
    assert ledger.snapshot() == (Decimal("5.000000"), [])


@pytest.mark.parametrize(
    "metadata", [[], "user", {"user_id": []}, {"user_id": " "}, {"user_id": 123}]
)
def test_invalid_verified_user_reference_never_credits(ledger, metadata):
    assert send(ledger, payment(metadata=metadata)).status_code == 400
    assert ledger.snapshot() == (Decimal("5.000000"), [])


def test_missing_metadata_acknowledges_without_credit(ledger):
    response = send(ledger, payment(metadata={}))
    assert response.status_code == 200
    assert response.json() == {"status": "ignored", "reason": "missing metadata"}
    assert ledger.snapshot() == (Decimal("5.000000"), [])


def test_missing_wallet_preserves_404_and_atomic_no_credit(ledger):
    response = send(ledger, payment(metadata={"user_id": "unknown-user"}))
    assert response.status_code == 404
    assert response.json()["detail"] == "User wallet not found"
    assert ledger.snapshot() == (Decimal("5.000000"), [])


@pytest.mark.parametrize("env", ["test", "local", "staging", "production"])
@pytest.mark.parametrize("missing", ["secret", "signature"])
def test_missing_signature_or_secret_is_never_acknowledged_in_any_env(
    ledger, monkeypatch, env, missing
):
    monkeypatch.setenv("ENV", env)
    if missing == "secret":
        monkeypatch.setattr(billing, "STRIPE_WEBHOOK_SECRET", None)
    raw = encoded(payment())
    headers = {"Stripe-Signature": signature(raw)} if missing == "secret" else {}
    assert ledger.client.post(PATH, content=raw, headers=headers).status_code == 400
    assert ledger.snapshot() == (Decimal("5.000000"), [])


@pytest.mark.parametrize("attack", ["wrong-secret", "stale", "tampered-body"])
def test_real_sdk_signature_rejection_happens_before_credit(ledger, attack):
    raw = encoded(payment())
    header = (
        signature(raw, secret="other-fixture")
        if attack == "wrong-secret"
        else signature(raw, timestamp=int(time.time()) - 601)
        if attack == "stale"
        else signature(raw)
    )
    if attack == "tampered-body":
        raw = raw.replace(b"1001", b"9999")
    assert (
        ledger.client.post(PATH, content=raw, headers={"Stripe-Signature": header}).status_code
        == 400
    )
    assert ledger.snapshot() == (Decimal("5.000000"), [])


@pytest.mark.parametrize(
    "raw", [b"not-json", b"[]", b"null", b"{}", b'{"type":"payment_intent.succeeded","data":{}}']
)
def test_signed_malformed_event_returns_400_without_partial_credit(ledger, raw):
    assert (
        ledger.client.post(
            PATH, content=raw, headers={"Stripe-Signature": signature(raw)}
        ).status_code
        == 400
    )
    assert ledger.snapshot() == (Decimal("5.000000"), [])


def test_database_failure_rolls_back_credit_and_returns_sanitized_error(ledger, monkeypatch):
    # বাংলা: বাস্তব SQL transaction চলার পর commit failure; provider verifier অক্ষত।
    from sqlalchemy.ext.asyncio import AsyncSessionTransaction

    original = AsyncSessionTransaction.__aexit__

    async def fail_commit(transaction, *exc):
        await transaction.rollback()
        raise RuntimeError("fixture-private-storage-detail")

    monkeypatch.setattr(AsyncSessionTransaction, "__aexit__", fail_commit)
    response = send(ledger, payment())
    monkeypatch.setattr(AsyncSessionTransaction, "__aexit__", original)
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert ledger.snapshot() == (Decimal("5.000000"), [])


@pytest.mark.parametrize("intent_id", ["", " ", None, 123, [], {}])
def test_invalid_provider_intent_id_cannot_create_unreplayable_credit(ledger, intent_id):
    assert send(ledger, payment(id=intent_id)).status_code == 400
    assert ledger.snapshot() == (Decimal("5.000000"), [])


def test_missing_sdk_is_explicit_503_not_success(ledger, monkeypatch):
    monkeypatch.setattr(billing, "stripe", None)
    response = send(ledger, payment())
    assert response.status_code == 503
    assert ledger.snapshot() == (Decimal("5.000000"), [])


def test_non_payment_event_acknowledges_without_credit(ledger):
    event = payment()
    event["type"] = "payment_intent.payment_failed"
    assert send(ledger, event).status_code == 200
    assert ledger.snapshot() == (Decimal("5.000000"), [])
