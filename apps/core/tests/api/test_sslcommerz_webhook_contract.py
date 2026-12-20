"""বাংলা: actual SSLCommerz verification transport→temporary wallet/ledger; live payment নয়।"""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import quote

import httpx
import pytest
from core.tests.api.test_stripe_webhook_contract import (
    ledger,  # noqa: F401 — existing DB fixture reuse।
)
from pydantic import SecretStr

from api.routes import billing_api as billing

PATH = "/api/billing/webhook/sslcommerz"
PASSWORD = "offline-store-password+fixture"


@pytest.fixture
def ssl(ledger, monkeypatch):
    state = SimpleNamespace(
        client=ledger.client,
        snapshot=ledger.snapshot,
        calls=[],
        status=200,
        error=None,
        body={
            "status": "VALID",
            "val_id": "v-fixture",
            "currency": "BDT",
            "amount": "1000.01",
            "value_a": "fixture-user",
        },
    )
    monkeypatch.setattr(billing, "SSLCOMMERZ_STORE_ID", "offline-store")
    monkeypatch.setattr(billing, "SSLCOMMERZ_STORE_PASSWORD", SecretStr(PASSWORD))
    # বাংলা: operator FX fixture; middleware/auth/provider decision replace নয়।
    monkeypatch.setattr(billing, "settings", SimpleNamespace(bdt_exchange_rate=Decimal("0.0085")))
    real_client = httpx.AsyncClient

    def provider(request):
        state.calls.append(request)
        if state.error:
            raise state.error
        return httpx.Response(
            state.status,
            content=state.body
            if isinstance(state.body, bytes)
            else json.dumps(state.body).encode(),
        )

    # বাংলা (#2719): billing এখন process-wide shared client নেয় — accessor-টাই offline transport-এ বদলাই
    # (per-call timeout=10.0 কল-সাইটে থাকে; shared singleton স্পর্শ হয় না)।
    offline_client = real_client(transport=httpx.MockTransport(provider))
    monkeypatch.setattr(billing, "get_shared_async_client", lambda: offline_client)
    return state


def post(ssl, **overrides):
    return ssl.client.post(PATH, json={"val_id": "v-fixture", **overrides})


def test_verified_transaction_uses_only_provider_money_and_owner_then_replays_once(ssl):
    response = post(ssl, amount="999999", currency="USD", value_a="attacker")
    assert response.status_code == 200
    assert ssl.snapshot() == (
        Decimal("13.500085"),
        [("v-fixture", "fixture-user", Decimal("8.500085"))],
    )
    assert post(ssl).status_code == 200
    assert "already credited" in post(ssl).json()["message"]
    assert len(ssl.snapshot()[1]) == 1
    query = ssl.calls[0].url.params
    assert query["store_passwd"] == PASSWORD
    assert query["val_id"] == "v-fixture"
    assert ssl.calls[0].url.copy_with(query=None) == billing.SSLCOMMERZ_VALIDATION_URL


def test_provider_form_ipn_is_supported(ssl):
    response = ssl.client.post(
        PATH, data={"val_id": "v-fixture", "amount": "999", "value_a": "attacker"}
    )
    assert response.status_code == 200
    assert ssl.snapshot()[0] == Decimal("13.500085")


@pytest.mark.parametrize("status", ["VALID", "VALIDATED"])
def test_both_verified_provider_statuses_are_supported(ssl, status):
    ssl.body["status"] = status
    assert post(ssl).status_code == 200


@pytest.mark.parametrize("status", ["FAILED", "CANCELLED", "INVALID", "", None])
def test_unverified_payment_never_credits(ssl, status):
    ssl.body["status"] = status
    assert post(ssl).status_code == 400
    assert ssl.snapshot() == (Decimal(5), [])


@pytest.mark.parametrize(
    "amount",
    ["0", "-1", "NaN", "Infinity", "-Infinity", "1e10000", "0.001", True, None, [], {}, "oops"],
)
def test_invalid_amount_is_400_and_atomic_no_write(ssl, amount):
    ssl.body["amount"] = amount
    assert post(ssl).status_code == 400
    assert ssl.snapshot() == (Decimal(5), [])


@pytest.mark.parametrize("currency", ["USD", "usd", "EUR", "", None, []])
def test_only_verified_bdt_amount_can_be_converted(ssl, currency):
    ssl.body["currency"] = currency
    assert post(ssl).status_code == 400
    assert ssl.snapshot() == (Decimal(5), [])


@pytest.mark.parametrize("val_id", ["different", None, "", 123, []])
def test_provider_response_must_bind_to_requested_validation_id(ssl, val_id):
    ssl.body["val_id"] = val_id
    assert post(ssl).status_code == 400
    assert ssl.snapshot() == (Decimal(5), [])


@pytest.mark.parametrize("user", [None, "", " ", [], 123])
def test_invalid_verified_user_never_credits(ssl, user):
    ssl.body["value_a"] = user
    assert post(ssl).status_code == 400
    assert ssl.snapshot() == (Decimal(5), [])


def test_missing_wallet_preserves_404(ssl):
    ssl.body["value_a"] = "unknown-user"
    assert post(ssl).status_code == 404
    assert ssl.snapshot() == (Decimal(5), [])


@pytest.mark.parametrize("rate", [None, "NaN", "Infinity", "-1", "0", "invalid"])
def test_unknown_or_invalid_fx_never_guesses_a_conversion(ssl, rate):
    billing.settings.bdt_exchange_rate = rate
    assert post(ssl).status_code == 503
    assert not ssl.calls
    assert ssl.snapshot() == (Decimal(5), [])


def test_wallet_scale_uses_explicit_decimal_half_even_rounding(ssl):
    billing.settings.bdt_exchange_rate = Decimal("0.0000005")
    ssl.body["amount"] = "3.00"
    assert post(ssl).status_code == 200
    assert ssl.snapshot()[1][0][2] == Decimal("0.000002")


@pytest.mark.parametrize(
    "payload", [[], None, "bad", {}, {"val_id": []}, {"val_id": 123}, {"val_id": " "}]
)
def test_bad_callback_is_400_before_provider_io(ssl, payload):
    assert ssl.client.post(PATH, json=payload).status_code == 400
    assert not ssl.calls
    assert ssl.snapshot() == (Decimal(5), [])


def test_malformed_json_is_400_before_provider_io(ssl):
    assert (
        ssl.client.post(
            PATH, content=b"bad-json", headers={"Content-Type": "application/json"}
        ).status_code
        == 400
    )
    assert not ssl.calls


@pytest.mark.parametrize("body", [b"not-json", [], None, "invalid"])
def test_provider_shape_failure_is_retryable_503(ssl, body):
    ssl.body = body
    assert post(ssl).status_code == 503
    assert ssl.snapshot() == (Decimal(5), [])


@pytest.mark.parametrize("failure", ["http", "timeout"])
def test_provider_failure_is_retryable_503_without_credit_or_secret_log(ssl, caplog, failure):
    if failure == "http":
        ssl.status = 503
    else:
        ssl.error = httpx.ReadTimeout("fixture provider timeout")
    assert post(ssl).status_code == 503
    assert PASSWORD not in caplog.text
    assert quote(PASSWORD, safe="") not in caplog.text
    assert ssl.snapshot() == (Decimal(5), [])


def test_secretstr_is_unwrapped_only_at_provider_boundary_and_not_logged(ssl, caplog):
    caplog.set_level(logging.INFO, logger="httpx")
    assert post(ssl).status_code == 200
    assert PASSWORD not in caplog.text
    assert quote(PASSWORD, safe="") not in caplog.text
    assert ssl.calls[0].url.params["store_passwd"] == PASSWORD


@pytest.mark.parametrize("missing", ["SSLCOMMERZ_STORE_ID", "SSLCOMMERZ_STORE_PASSWORD"])
def test_missing_credentials_is_explicit_503_without_provider_io(ssl, monkeypatch, missing):
    monkeypatch.setattr(billing, missing, None)
    assert post(ssl).status_code == 503
    assert not ssl.calls
    assert ssl.snapshot() == (Decimal(5), [])


def test_payment_settings_are_real_env_backed_optional_and_masked(monkeypatch):
    from core.config import Settings

    monkeypatch.setenv("SSLCOMMERZ_STORE_ID", "offline-store")
    monkeypatch.setenv("SSLCOMMERZ_STORE_PASSWORD", PASSWORD)
    monkeypatch.setenv("BDT_EXCHANGE_RATE", "0.0085")
    settings = Settings(_env_file=None)
    assert settings.sslcommerz_store_id == "offline-store"
    assert settings.sslcommerz_store_password.get_secret_value() == PASSWORD
    assert PASSWORD not in repr(settings)
    assert settings.bdt_exchange_rate == Decimal("0.0085")


def test_fx_default_is_unknown_not_a_guessed_market_quote(monkeypatch):
    from core.config import Settings

    monkeypatch.delenv("BDT_EXCHANGE_RATE", raising=False)
    assert Settings(_env_file=None).bdt_exchange_rate is None


@pytest.mark.parametrize("rate", ["0", "-1", "NaN", "Infinity", "invalid"])
def test_invalid_operator_fx_is_rejected_by_real_settings(monkeypatch, rate):
    from core.config import Settings
    from pydantic import ValidationError

    monkeypatch.setenv("BDT_EXCHANGE_RATE", rate)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_conversion_below_wallet_precision_cannot_create_zero_value_credit(ssl):
    billing.settings.bdt_exchange_rate = Decimal("0.0000000001")
    ssl.body["amount"] = "0.01"
    assert post(ssl).status_code == 400
    assert ssl.snapshot() == (Decimal(5), [])


@pytest.mark.parametrize("amount", [1000.01, 1000, "1000.01"])
def test_provider_json_number_or_string_uses_same_exact_decimal_rule(ssl, amount):
    ssl.body["amount"] = amount
    assert post(ssl).status_code == 200
    expected = (Decimal(str(amount)) * Decimal("0.0085")).quantize(Decimal("0.000001"))
    assert ssl.snapshot()[1][0][2] == expected


def test_storage_failure_rolls_back_wallet_and_ledger_together(ssl, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSessionTransaction

    original = AsyncSessionTransaction.__aexit__

    async def fail_commit(transaction, *exc):
        await transaction.rollback()
        raise RuntimeError("offline-fixture-database-failure")

    monkeypatch.setattr(AsyncSessionTransaction, "__aexit__", fail_commit)
    response = post(ssl)
    monkeypatch.setattr(AsyncSessionTransaction, "__aexit__", original)
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert ssl.snapshot() == (Decimal(5), [])
