from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from core.api.routes import billing_api as billing
from core.services.billing.billing_plans import (
    CheckoutRequest,
    SUBSCRIPTION_PLANS,
    build_checkout_return_urls,
)


@pytest.fixture
def stripe_checkout(monkeypatch):
    calls: list[dict] = []
    session = SimpleNamespace(id="cs_offline_fixture", url="https://checkout.stripe.com/c/pay/offline")

    def create(**kwargs):
        calls.append(kwargs)
        return session

    fake_stripe = SimpleNamespace(
        api_key=None,
        checkout=SimpleNamespace(Session=SimpleNamespace(create=create)),
    )

    async def run_in_threadpool(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(billing, "stripe", fake_stripe)
    monkeypatch.setattr(billing, "STRIPE_ENABLED", True)
    monkeypatch.setattr(billing, "_raw_stripe_key", "sk_test_fixture")
    monkeypatch.setattr(
        billing,
        "_checkout_return_urls",
        lambda: (
            "https://app.example.test/billing/success?session_id={CHECKOUT_SESSION_ID}",
            "https://app.example.test/billing/cancel",
        ),
    )
    monkeypatch.setattr(billing, "run_in_threadpool", run_in_threadpool)
    return calls


def test_checkout_return_urls_require_a_trusted_first_party_base():
    success_url, cancel_url = build_checkout_return_urls(
        "https://app.example.test/base/", "production"
    )
    assert success_url.startswith("https://app.example.test/base/")
    assert cancel_url == "https://app.example.test/base/billing/cancel"
    with pytest.raises(ValueError):
        build_checkout_return_urls("http://app.example.test", "production")
    with pytest.raises(ValueError):
        build_checkout_return_urls("https://user@app.example.test", "development")


@pytest.mark.asyncio
async def test_subscription_checkout_uses_server_catalog_identity_and_redirects(stripe_checkout):
    plan = SUBSCRIPTION_PLANS["pro"]
    result = await billing.create_checkout_session(
        CheckoutRequest(
            price_id=plan.id,
            success_url="https://attacker.example/collect",
            cancel_url="https://attacker.example/again",
        ),
        token_payload={"sub": "tenant-a"},
    )

    assert result["session_id"] == "cs_offline_fixture"
    checkout = stripe_checkout[0]
    assert checkout["line_items"] == [{"price": plan.id, "quantity": 1}]
    assert checkout["client_reference_id"] == "tenant-a"
    assert checkout["metadata"] == {"price_id": plan.id, "user_id": "tenant-a"}
    assert checkout["success_url"].startswith("https://app.example.test/")
    assert checkout["cancel_url"] == "https://app.example.test/billing/cancel"
    assert "attacker.example" not in str(checkout)


@pytest.mark.asyncio
async def test_subscription_checkout_rejects_unknown_price_and_identity_mismatch(stripe_checkout):
    with pytest.raises(HTTPException) as unknown:
        await billing.create_checkout_session(
            CheckoutRequest(price_id="price_attacker_controlled"),
            token_payload={"sub": "tenant-a"},
        )
    assert unknown.value.status_code == 422

    with pytest.raises(HTTPException) as mismatch:
        await billing.create_checkout_session(
            CheckoutRequest(price_id=SUBSCRIPTION_PLANS["pro"].id, user_id="tenant-b"),
            token_payload={"sub": "tenant-a"},
        )
    assert mismatch.value.status_code == 403
    assert stripe_checkout == []


@pytest.mark.asyncio
async def test_top_up_creates_provider_session_with_server_amount_metadata(stripe_checkout, monkeypatch):
    async def ensure_wallet(_session, _user_id):
        return None

    monkeypatch.setattr(billing, "_ensure_wallet", ensure_wallet)
    result = await billing.add_funds(
        amount=12.34,
        token_payload={"sub": "tenant-a"},
        session=object(),
    )

    assert result["status"] == "pending"
    checkout = stripe_checkout[0]
    assert checkout["mode"] == "payment"
    assert checkout["line_items"][0]["price_data"]["unit_amount"] == 1234
    assert checkout["client_reference_id"] == "tenant-a"
    assert checkout["payment_intent_data"]["metadata"] == {
        "user_id": "tenant-a",
        "kind": "wallet_topup",
        "expected_amount_cents": "1234",
    }
    assert "attacker" not in str(checkout)


@pytest.mark.parametrize("amount", [float("nan"), float("inf"), -1, 0, 10_000.01, 1.001])
@pytest.mark.asyncio
async def test_top_up_rejects_invalid_amounts_before_provider_call(stripe_checkout, amount):
    with pytest.raises(HTTPException) as error:
        await billing.add_funds(
            amount=amount,
            token_payload={"sub": "tenant-a"},
            session=object(),
        )
    assert error.value.status_code == 400
    assert stripe_checkout == []
