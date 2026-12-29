"""বাংলা: pinned Stripe SDK/signature→actual HTTP→temporary wallet/ledger; live payment নয়।"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from decimal import Decimal
from types import SimpleNamespace

import pytest
from core.security.authentication.auth_middleware import AuthMiddleware
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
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
        "metadata": {
            "user_id": "fixture-user",
            "kind": "wallet_topup",
            "expected_amount_cents": "1001",
        },
    }
    obj.update(changes)
    if "amount_received" in changes and "metadata" not in changes:
        received = obj.get("amount_received")
        if type(received) is int:
            obj["metadata"]["expected_amount_cents"] = str(received)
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

    # বাংলা মন্তব্য (#3015): অফলাইন কন্ট্রাক্ট টেস্টে Supabase admin নেই —
    # tier_metadata_writer-এর নিজস্ব চুক্তি test_tier_metadata_writer.py-এ যাচাইকৃত।
    async def _noop_write_user_tier(user_id: str, tier: str, *, source: str = "billing") -> str:
        return tier

    monkeypatch.setattr(billing.tier_metadata_writer, "write_user_tier", _noop_write_user_tier)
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


@pytest.mark.parametrize(
    "metadata",
    [
        {"user_id": "fixture-user", "kind": "subscription"},
        {"user_id": "fixture-user", "kind": "wallet_topup", "expected_amount_cents": "1000"},
        {"user_id": "fixture-user", "kind": "wallet_topup"},
    ],
)
def test_topup_webhook_requires_matching_server_metadata(ledger, metadata):
    assert send(ledger, payment(metadata=metadata)).status_code == 400
    assert ledger.snapshot() == (Decimal("5.000000"), [])


def test_missing_wallet_preserves_404_and_atomic_no_credit(ledger):
    response = send(
        ledger,
        payment(
            metadata={
                "user_id": "unknown-user",
                "kind": "wallet_topup",
                "expected_amount_cents": "1001",
            }
        ),
    )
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


def checkout(**changes):
    # বাংলা: বাস্তব subscription Checkout producer-এর metadata/reference shape।
    event = payment()
    event["type"] = "checkout.session.completed"
    event["data"]["object"] = {
        "id": "cs_fixture",
        "object": "checkout.session",
        "mode": "subscription",
        "status": "complete",
        "payment_status": "paid",
        "client_reference_id": "fixture-user",
        "subscription": "sub_fixture",
        "metadata": {"price_id": "price_pro_monthly", "user_id": "fixture-user"},
        **changes,
    }
    return event


@pytest.fixture
def entitlements(monkeypatch):
    import sys
    import threading
    from unittest.mock import Mock

    class Store:
        def __init__(self):
            self.documents = {}
            self.writes = []
            self.threads = []
            self.failure = None
            self.fail_after_write = False

        def collection(self, name):
            assert name == "admin_users"
            return self

        def document(self, user_id):
            assert user_id == "fixture-user"
            return self

        def update(self, data):
            self.threads.append(threading.get_ident())
            if self.failure and not self.fail_after_write:
                raise self.failure
            self.documents.update(data)
            self.writes.append(dict(data))
            if self.failure:
                raise self.failure

    store = Store()
    capture = Mock()
    monkeypatch.setattr(billing, "get_firestore_client", lambda: store)
    # বাংলা: telemetry transport-ও offline; signature/entitlement সিদ্ধান্ত mock নয়।
    monkeypatch.setitem(
        sys.modules,
        "core.observability.posthog_client",
        SimpleNamespace(posthog_client=SimpleNamespace(capture=capture)),
    )
    return SimpleNamespace(store=store, capture=capture)


@pytest.mark.parametrize("event_type", ["checkout.session.completed", "checkout.session.async_payment_succeeded"])
@pytest.mark.parametrize("payment_status", ["paid", "no_payment_required"])
def test_subscription_persists_before_ack_and_replay_has_no_wallet_side_effect(
    ledger, entitlements, event_type, payment_status
):
    event = checkout(payment_status=payment_status)
    event["type"] = event_type
    for _ in range(2):
        response = send(ledger, event)
        assert response.status_code == 200
    assert entitlements.store.documents == {
        "subscription_status": "active",
        "subscription_id": "sub_fixture",
        "plan_id": "price_pro_monthly",
    }
    assert len(entitlements.store.writes) == 2
    assert ledger.snapshot() == (Decimal("5.000000"), [])


def test_unpaid_completion_waits_for_delayed_payment_success(ledger, entitlements):
    event = checkout(payment_status="unpaid")
    assert send(ledger, event).status_code == 200
    assert entitlements.store.documents == {}
    entitlements.capture.assert_not_called()
    event["type"] = "checkout.session.async_payment_succeeded"
    event["data"]["object"]["payment_status"] = "paid"
    assert send(ledger, event).status_code == 200
    assert entitlements.store.documents["subscription_status"] == "active"


@pytest.mark.parametrize("mode", ["payment", "setup"])
def test_non_subscription_checkout_does_not_grant_entitlement(ledger, entitlements, mode):
    assert send(ledger, checkout(mode=mode)).status_code == 200
    assert entitlements.store.documents == {}
    entitlements.capture.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"mode": None}, {"mode": "unknown"}, {"mode": []}, {"status": None}, {"status": "open"},
        {"status": "expired"}, {"payment_status": None}, {"payment_status": "unknown"},
        {"payment_status": []},
        {"client_reference_id": None}, {"client_reference_id": ""},
        {"client_reference_id": " "}, {"client_reference_id": 5},
        {"client_reference_id": "users/other"}, {"client_reference_id": {}},
        {"subscription": None}, {"subscription": ""}, {"subscription": {}},
        {"subscription": " "}, {"subscription": 4},
        {"metadata": None}, {"metadata": []}, {"metadata": {}},
        {"metadata": {"price_id": ""}}, {"metadata": {"price_id": 4}},
        {"metadata": {"price_id": " "}},
    ],
)
def test_invalid_subscription_never_writes_or_emits_success(ledger, entitlements, changes):
    assert send(ledger, checkout(**changes)).status_code == 400
    assert entitlements.store.documents == {}
    entitlements.capture.assert_not_called()
    assert ledger.snapshot() == (Decimal("5.000000"), [])


@pytest.mark.parametrize("obj", [None, [], "invalid"])
def test_malformed_checkout_object_is_400(ledger, entitlements, obj):
    event = checkout()
    event["data"]["object"] = obj
    assert send(ledger, event).status_code == 400
    assert entitlements.store.documents == {}


@pytest.mark.parametrize("failure_point", ["absent", "resolve", "collection", "document", "update"])
def test_store_failure_is_sanitized_retryable_and_redelivery_recovers(
    ledger, entitlements, monkeypatch, failure_point
):
    from unittest.mock import Mock

    store = entitlements.store
    marker = "fixture-private-store-detail"
    error = RuntimeError(marker)
    if failure_point == "absent":
        monkeypatch.setattr(billing, "get_firestore_client", lambda: None)
    elif failure_point == "resolve":
        monkeypatch.setattr(billing, "get_firestore_client", Mock(side_effect=error))
    elif failure_point in {"collection", "document"}:
        monkeypatch.setattr(store, failure_point, Mock(side_effect=error))
    else:
        store.failure = error
    from loguru import logger

    messages = []
    sink = logger.add(lambda message: messages.append(str(message)))
    try:
        response = send(ledger, checkout())
    finally:
        logger.remove(sink)
    assert response.status_code == 503
    assert response.json() == {"detail": "Subscription persistence unavailable; retry delivery"}
    assert marker not in "".join(messages)
    assert store.documents == {}
    entitlements.capture.assert_not_called()
    # বাংলা: পরের delivery-তে fresh client; in-process dedup retry আটকাবে না।
    recovered = type(store)()
    monkeypatch.setattr(billing, "get_firestore_client", lambda: recovered)
    assert send(ledger, checkout()).status_code == 200
    assert recovered.documents["subscription_id"] == "sub_fixture"
    assert ledger.snapshot() == (Decimal("5.000000"), [])


def test_ambiguous_write_timeout_can_be_safely_redelivered(ledger, entitlements):
    store = entitlements.store
    store.failure = TimeoutError("fixture-private-timeout")
    store.fail_after_write = True
    assert send(ledger, checkout()).status_code == 503
    persisted = dict(store.documents)
    store.failure = None
    assert send(ledger, checkout()).status_code == 200
    assert store.documents == persisted
    assert ledger.snapshot() == (Decimal("5.000000"), [])


def test_sync_store_io_runs_outside_event_loop(ledger, entitlements):
    import threading

    async def event_loop_thread():
        return threading.get_ident()

    loop_thread = ledger.client.portal.call(event_loop_thread)
    assert send(ledger, checkout()).status_code == 200
    assert entitlements.store.threads
    assert all(thread != loop_thread for thread in entitlements.store.threads)


def test_analytics_failure_does_not_retry_successful_entitlement(ledger, entitlements):
    entitlements.capture.side_effect = RuntimeError("fixture-private-telemetry")
    assert send(ledger, checkout()).status_code == 200
    assert entitlements.store.documents["subscription_status"] == "active"


def test_bad_signature_cannot_touch_entitlement_store(ledger, entitlements):
    assert send(ledger, checkout(), secret="wrong-fixture").status_code == 400
    assert entitlements.store.documents == {}
    entitlements.capture.assert_not_called()


@pytest.mark.parametrize("data", [None, [], "invalid", {}])
def test_malformed_checkout_data_is_400(ledger, entitlements, data):
    event = checkout()
    event["data"] = data
    assert send(ledger, event).status_code == 400
    assert entitlements.store.documents == {}
    entitlements.capture.assert_not_called()


def test_async_payment_failure_never_grants_subscription(ledger, entitlements):
    event = checkout(payment_status="unpaid")
    event["type"] = "checkout.session.async_payment_failed"
    assert send(ledger, event).status_code == 200
    assert entitlements.store.documents == {}
    entitlements.capture.assert_not_called()


def test_success_analytics_observes_confirmed_durable_state(ledger, entitlements):
    observed = []
    entitlements.capture.side_effect = lambda **kwargs: observed.append(
        (dict(entitlements.store.documents), kwargs)
    )
    assert send(ledger, checkout()).status_code == 200
    assert observed == [(
        {"subscription_status": "active", "subscription_id": "sub_fixture", "plan_id": "price_pro_monthly"},
        {"distinct_id": "fixture-user", "event": "subscription_completed",
         "properties": {"subscription_id": "sub_fixture", "price_id": "price_pro_monthly"}},
    )]
