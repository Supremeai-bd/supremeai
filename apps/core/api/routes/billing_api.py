# Secure billing and transactional routing endpoints
# বাংলা মন্তব্য: ওয়ালেট ব্যালেন্স চেক, পেমেন্ট টপ-আপ, এবং স্ট্রাইপ/লোকাল পেমেন্ট গেটওয়ে ওয়েবহুক রাউট।

import logging
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

import httpx

try:
    import stripe
except ImportError:
    stripe = None
from core.config import settings
from core.http_client import get_shared_async_client
from core.llm.token_deductor import TokenDeductor
from core.monitoring.logging_config import logger
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm.exc import StaleDataError
from starlette.concurrency import run_in_threadpool

from api.dependencies import get_current_user_token
from database.session import get_db_session
from models.wallet import TransactionLedgerEntry, UserWallet
from services.billing import billing_plans, tier_metadata_writer
from services.storage.gcp_firestore import get_firestore_client

router = APIRouter(prefix="/api/billing", tags=["Billing & Credit Wallet"])
token_deductor = TokenDeductor()

_raw_stripe_key = settings.stripe_api_key.get_secret_value() if settings.stripe_api_key else None
# FINAL-TEST FIX (2026-09-13): the deployment's STRIPE_SECRET_KEY was an
# "mk_..." restricted-key ID (not a usable sk_live_/sk_test_ key), so every
# checkout failed with an opaque provider error mid-request. Detect obviously
# invalid key shapes at import and treat Stripe as unconfigured instead.
if _raw_stripe_key and not _raw_stripe_key.startswith(
    ("sk_live_", "sk_test_", "rk_live_", "rk_test_")
):
    logger.warning(
        "STRIPE_SECRET_KEY is present but does not look like a Stripe secret key "
        f"(starts with '{_raw_stripe_key[:3]}…'). Stripe checkout will be disabled "
        "until a valid sk_live_/sk_test_ key is configured. Wallet/budget endpoints "
        "keep working without it."
    )
    _raw_stripe_key = None
if stripe is not None:
    stripe.api_key = _raw_stripe_key
    STRIPE_ENABLED = bool(_raw_stripe_key)
else:
    STRIPE_ENABLED = False
STRIPE_WEBHOOK_SECRET = getattr(settings, "stripe_webhook_secret", None)

SSLCOMMERZ_VALIDATION_URL = "https://securepay.sslcommerz.com/validator/api/validationserverAPI.php"
SSLCOMMERZ_STORE_ID = getattr(settings, "sslcommerz_store_id", None)
SSLCOMMERZ_STORE_PASSWORD = getattr(settings, "sslcommerz_store_password", None)


def _checkout_return_urls() -> tuple[str, str]:
    try:
        return billing_plans.build_checkout_return_urls(
            getattr(settings, "frontend_base_url", ""), getattr(settings, "env", "")
        )
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


class _PaymentQueryLogFilter(logging.Filter):
    """বাংলা: official GET validation protocol-এর credentials httpx URL-log-এ নয়।"""

    def filter(self, record: logging.LogRecord) -> bool:
        if "store_passwd=" in record.getMessage():
            record.msg = "Payment validation HTTP request (credential query redacted)"
            record.args = ()
        return True


_httpx_logger = logging.getLogger("httpx")
if not any(type(item).__name__ == "_PaymentQueryLogFilter" for item in _httpx_logger.filters):
    _httpx_logger.addFilter(_PaymentQueryLogFilter())


async def _verify_sslcommerz_transaction(val_id: str) -> dict | None:
    """বাংলা: official GET validation API; provider outage ≠ invalid customer payment।"""
    if not SSLCOMMERZ_STORE_ID or not SSLCOMMERZ_STORE_PASSWORD:
        raise HTTPException(status_code=503, detail="Payment validation unavailable")
    password = SSLCOMMERZ_STORE_PASSWORD
    if isinstance(password, SecretStr):
        password = password.get_secret_value()
    try:
        client = get_shared_async_client()
        resp = await client.get(
            SSLCOMMERZ_VALIDATION_URL,
            params={
                "val_id": val_id,
                "store_id": SSLCOMMERZ_STORE_ID,
                "store_passwd": password,
                "format": "json",
            },
            timeout=10.0,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid provider response")
    except (httpx.HTTPError, ValueError) as exc:
        # বাংলা মন্তব্য: exception URL-এ credential থাকতে পারে; type ছাড়া detail log নয়।
        logger.warning("SSLCommerz validation unavailable ({})", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Payment validation unavailable") from None
    return data if data.get("status") in ("VALID", "VALIDATED") else None


# Pre-seed default user wallet with SignUp Bonus
# বাংলা মন্তব্য: নতুন ইউজারের জন্য $5.00 বোনাস ক্রেডিট সহ ওয়ালেট ইনিশিয়ালাইজ করা হচ্ছে
async def _ensure_wallet(session: AsyncSession, user_id: str) -> UserWallet:
    result = await session.execute(select(UserWallet).where(UserWallet.user_id == user_id))
    wallet = result.scalars().first()
    if not wallet:
        wallet = UserWallet(
            user_id=user_id,
            balance_usd=Decimal("5.000000"),
            monthly_allowance_usd=Decimal("0.000000"),
            version=1,
        )
        session.add(wallet)
        await session.commit()
    return wallet


# ==========================================
# 📊 ROUTE: Fetch Current Wallet Details
# ==========================================
@router.get("/wallet")
async def get_wallet_balance(
    token_payload: dict = Depends(get_current_user_token),
    session: AsyncSession = Depends(get_db_session),
):
    user_id = token_payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")
    wallet = await _ensure_wallet(session, user_id)
    return {
        "user_id": wallet.user_id,
        "balance_usd": float(wallet.balance_usd),
        "monthly_allowance_usd": float(wallet.monthly_allowance_usd),
    }


# ==========================================
# 💰 ROUTE: Pre-flight Budget Check (parity audit fix)
# ==========================================
# বাংলা মন্তব্য: useBudgetCheck হুক দীর্ঘদিন /api/admin/metrics/cost কল করত
# (এন্ডপয়েন্ট কখনোই ছিল না → প্রতিটি প্রি-ফ্লাইট চেক নীরবে 404 খেত)। এখন সঠিক
# ওয়ালেট-ভিত্তিক বাজেট যাচাই: estimated খরচ ব্যালেন্স ছাড়ালে 402 Payment Required।
@router.get("/budget-check")
async def check_budget(
    estimated: float = 0.0,
    token_payload: dict = Depends(get_current_user_token),
    session: AsyncSession = Depends(get_db_session),
):
    """Pre-flight budget verification for consequential operations.

    Returns 402 Payment Required when the estimated cost exceeds the caller's
    wallet balance, so clients can block the operation before any spend occurs.
    """
    user_id = token_payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")
    if estimated < 0:
        raise HTTPException(status_code=422, detail="Estimated cost must be non-negative")

    wallet = await _ensure_wallet(session, user_id)
    balance = float(wallet.balance_usd)
    if balance < estimated:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=(
                f"Insufficient budget: estimated ${estimated:.4f} exceeds "
                f"wallet balance ${balance:.4f}."
            ),
        )

    return {
        "ok": True,
        "sufficient": True,
        "estimated_cost_usd": round(estimated, 6),
        "balance_usd": balance,
        "remaining_usd": round(balance - estimated, 6),
    }


# ==========================================
# 📊 ROUTE: Fetch Transaction History Log
# ==========================================
@router.get("/history")
async def get_transaction_history(
    token_payload: dict = Depends(get_current_user_token),
    session: AsyncSession = Depends(get_db_session),
):
    user_id = token_payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")
    result = await session.execute(
        select(TransactionLedgerEntry)
        .where(TransactionLedgerEntry.user_id == user_id)
        .order_by(TransactionLedgerEntry.timestamp.desc())
    )
    entries = result.scalars().all()
    return [
        {
            "transaction_id": entry.transaction_id,
            "user_id": entry.user_id,
            "amount_usd": float(entry.amount_usd),
            "transaction_type": entry.transaction_type,
            "description": entry.description,
            "timestamp": entry.timestamp.isoformat() if entry.timestamp else None,
        }
        for entry in entries
    ]


# ==========================================
# 💳 ROUTE: Add Funds / TopUp Checkout
# ==========================================
@router.post("/add-funds")
async def add_funds(
    amount: float,
    token_payload: dict = Depends(get_current_user_token),
    session: AsyncSession = Depends(get_db_session),
):
    """Create a real Stripe one-time checkout; never fabricate a pending URL."""
    try:
        amount_cents = billing_plans.top_up_amount_cents(amount)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    user_id = str(token_payload.get("sub") or "").strip()
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")
    if not STRIPE_ENABLED or stripe is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payment processing is temporarily unavailable",
        )

    success_url, cancel_url = _checkout_return_urls()
    await _ensure_wallet(session, user_id)
    try:
        stripe.api_key = _raw_stripe_key
        stripe_session = await run_in_threadpool(
            stripe.checkout.Session.create,
            payment_method_types=["card"],
            line_items=[
                {
                    "price_data": {
                        "currency": "usd",
                        "unit_amount": amount_cents,
                        "product_data": {"name": "SupremeAI wallet top-up"},
                    },
                    "quantity": 1,
                }
            ],
            mode="payment",
            success_url=success_url,
            cancel_url=cancel_url,
            client_reference_id=user_id,
            metadata={
                "user_id": user_id,
                "kind": "wallet_topup",
                "expected_amount_cents": str(amount_cents),
            },
            payment_intent_data={
                "metadata": {
                    "user_id": user_id,
                    "kind": "wallet_topup",
                    "expected_amount_cents": str(amount_cents),
                }
            },
        )
        checkout_id = getattr(stripe_session, "id", None)
        checkout_url = getattr(stripe_session, "url", None)
        if not isinstance(checkout_id, str) or not checkout_id.strip() or not isinstance(checkout_url, str):
            raise ValueError("Stripe returned an incomplete checkout session")
        return {
            "status": "pending",
            "checkout_id": checkout_id,
            "checkout_url": checkout_url,
            "message": "Checkout created. Wallet credit is applied only after verified payment.",
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Stripe top-up checkout failed (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payment processing is temporarily unavailable",
        ) from None


# ==========================================
# 💳 ROUTE: Subscription Plans
# ==========================================
@router.get("/plans")
async def get_subscription_plans():
    return {"plans": billing_plans.SUBSCRIPTION_PLANS}


# ==========================================
# 💳 ROUTE: Create Checkout Session
# ==========================================
@router.post("/checkout")
async def create_checkout_session(
    payload: billing_plans.CheckoutRequest, token_payload: dict = Depends(get_current_user_token)
):
    """Create a subscription checkout from the server-owned plan catalog."""
    user_id = str(token_payload.get("sub") or "").strip()
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")
    if payload.user_id is not None and payload.user_id != user_id:
        raise HTTPException(status_code=403, detail="Checkout identity does not match token")

    allowed_price_ids = {
        plan.id for name, plan in billing_plans.SUBSCRIPTION_PLANS.items() if name != "free" and plan.id
    }
    if payload.price_id not in allowed_price_ids:
        raise HTTPException(status_code=422, detail="Unknown or non-purchasable subscription plan")
    if not STRIPE_ENABLED or stripe is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payment processing is temporarily unavailable",
        )

    success_url, cancel_url = _checkout_return_urls()
    try:
        stripe.api_key = _raw_stripe_key
        stripe_session = await run_in_threadpool(
            stripe.checkout.Session.create,
            payment_method_types=["card"],
            line_items=[{"price": payload.price_id, "quantity": 1}],
            mode="subscription",
            success_url=success_url,
            cancel_url=cancel_url,
            client_reference_id=user_id,
            metadata={"price_id": payload.price_id, "user_id": user_id},
            # বাংলা মন্তব্য (#3015): subscription_data.metadata Stripe subscription-এ কপি হয় —
            # ভবিষ্যতের customer.subscription.updated/deleted reverse-write এখান থেকে
            # user_id/price_id রিজলভ করবে (সেশন metadata কেবল session ইভেন্টে থাকে)।
            subscription_data={
                "metadata": {"price_id": payload.price_id, "user_id": user_id},
            },
        )
        session_id = getattr(stripe_session, "id", None)
        checkout_url = getattr(stripe_session, "url", None)
        if not isinstance(session_id, str) or not session_id.strip() or not isinstance(checkout_url, str):
            raise ValueError("Stripe returned an incomplete checkout session")
        return {"status": "success", "session_id": session_id, "url": checkout_url}
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Stripe subscription checkout failed (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payment processing is temporarily unavailable",
        ) from None


# ==========================================
# 🕸️ ROUTE: Stripe Webhook Listener
# ==========================================
@router.post("/webhook/stripe")
async def stripe_webhook(request: Request, session: AsyncSession = Depends(get_db_session)):
    """
    Zero-Gap Stripe Webhook with strict signature validation and atomic DB updates.
    """
    payload = await request.body()
    sig_header = request.headers.get("Stripe-Signature")

    # Bangla comment: সিক্রেট বা সিগনেচার হেডার মিসিং থাকলে HTTP 400 রিজেক্ট করা হচ্ছে যাতে Stripe ফেইলিয়র সনাক্ত করতে পারে।
    if not STRIPE_WEBHOOK_SECRET or not sig_header:
        logger.warning("Stripe webhook rejected: Missing webhook secret or signature header.")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing Stripe webhook secret or signature header",
        )

    if stripe is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Stripe is not installed or available",
        )

    try:
        # বাংলা মন্তব্য: Settings SecretStr masked রাখে; SDK boundary-তেই কেবল unwrap।
        secret = STRIPE_WEBHOOK_SECRET
        if isinstance(secret, SecretStr):
            secret = secret.get_secret_value()
        event = stripe.Webhook.construct_event(payload, sig_header, secret)
        # বাংলা মন্তব্য: pinned SDK17-এর Event/StripeObject dict নয়; শুধু verified event normalize।
        if isinstance(event, stripe.Event):
            event = event.to_dict()
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise ValueError("Invalid event structure")
    except stripe.SignatureVerificationError as e:
        logger.warning("Invalid Stripe signature detected. Dropping request.")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid signature"
        ) from e
    except (ValueError, AttributeError, TypeError, KeyError) as e:
        logger.warning("Invalid Stripe webhook payload")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Payload validation failed"
        ) from e

    user_id: str | None = None
    try:
        if event["type"] == "payment_intent.succeeded":
            # বাংলা মন্তব্য: USD wallet-এ শুধু positive integer USD cents; float/FX অনুমান নয়।
            data = event.get("data")
            payment_intent = data.get("object") if isinstance(data, dict) else None
            if not isinstance(payment_intent, dict):
                raise HTTPException(status_code=400, detail="Invalid payment intent")
            amount_cents = payment_intent.get("amount_received")
            payment_id = payment_intent.get("id")
            metadata = payment_intent.get("metadata", {})
            expected_amount_cents = metadata.get("expected_amount_cents") if isinstance(metadata, dict) else None
            if (
                not isinstance(payment_id, str)
                or not payment_id.strip()
                or type(amount_cents) is not int
                or amount_cents <= 0
                or amount_cents > 1_000_000
                or payment_intent.get("currency") != "usd"
                or not isinstance(metadata, dict)
            ):
                raise HTTPException(status_code=400, detail="Invalid USD payment intent")
            user_id = metadata.get("user_id")
            if user_id is not None and (not isinstance(user_id, str) or not user_id.strip()):
                raise HTTPException(status_code=400, detail="Invalid payment user reference")
            amount_received = Decimal(amount_cents) / Decimal(100)

            if not user_id:
                logger.error(f"Payment intent {payment_intent['id']} missing user_id in metadata.")
                return {"status": "ignored", "reason": "missing metadata"}
            if (
                metadata.get("kind") != "wallet_topup"
                or expected_amount_cents != str(amount_cents)
            ):
                raise HTTPException(status_code=400, detail="Unsupported or mismatched payment purpose")

            # R2-06 FIX (idempotency): Stripe delivers at-least-once — replays of
            # payment_intent.succeeded used to double-credit wallets. Mirror the
            # SSLCommerz pattern: ledger pre-check + 200 "already processed" so
            # Stripe stops retrying instead of getting a 500 forever.
            async with session.begin():
                existing_tx = await session.execute(
                    select(TransactionLedgerEntry).where(
                        TransactionLedgerEntry.transaction_id == payment_intent["id"]
                    )
                )
                if existing_tx.scalars().first():
                    logger.info(
                        f"Stripe payment_intent {payment_intent['id']} already processed. "
                        "Returning idempotent success."
                    )
                    return {
                        "status": "processed",
                        "message": "Transaction already credited via Stripe.",
                    }

                # D-1 fix (#2733): wallet read-modify-write-এ row lock বাধ্যতামূলক —
                # ledger pre-check কেবল একই transaction_id-র replay আটকায়; দুটি
                # ভিন্ন concurrent transaction একই wallet row-তে পড়লে lock ছাড়া
                # lost update হয় (under-credit)। SSLCommerz pattern-এর হুবহু মিরর।
                result = await session.execute(
                    select(UserWallet)
                    .where(UserWallet.user_id == user_id)
                    .with_for_update(nowait=False)
                )
                wallet = result.scalars().first()

                if not wallet:
                    logger.error(f"Wallet not found for user: {user_id} during top-up.")
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="User wallet not found",
                    )

                wallet.balance_usd += amount_received

                entry = TransactionLedgerEntry(
                    transaction_id=payment_intent["id"],
                    user_id=user_id,
                    amount_usd=amount_received,
                    transaction_type="stripe_topup",
                    description=f"Stripe Top-up (Intent: {payment_intent['id']})",
                )
                session.add(entry)

            logger.info(f"Successfully credited ${amount_received} to user {user_id}")

        elif event["type"] in (
            "checkout.session.completed", "checkout.session.async_payment_succeeded"
        ):
            data = event.get("data")
            checkout = data.get("object") if isinstance(data, dict) else None
            if not isinstance(checkout, dict):
                raise HTTPException(status_code=400, detail="Invalid checkout session")
            mode = checkout.get("mode")
            # বাংলা: একই webhook-এর payment/setup checkout subscription entitlement নয়।
            if mode in ("payment", "setup"):
                return {"status": "ignored", "reason": "not a subscription checkout"}
            if mode != "subscription" or checkout.get("status") != "complete":
                raise HTTPException(status_code=400, detail="Invalid subscription checkout")
            payment_status = checkout.get("payment_status")
            # বাংলা: delayed method-এর completed ≠ paid; async success-এ grant হবে।
            # Stripe17 Session.payment_status contract: paid/unpaid/no_payment_required।
            if payment_status == "unpaid":
                return {"status": "ignored", "reason": "awaiting payment"}
            if payment_status not in ("paid", "no_payment_required"):
                raise HTTPException(status_code=400, detail="Invalid checkout payment status")
            user_id = checkout.get("client_reference_id")
            subscription_id = checkout.get("subscription")
            metadata = checkout.get("metadata")
            price_id = metadata.get("price_id") if isinstance(metadata, dict) else None
            metadata_user_id = metadata.get("user_id") if isinstance(metadata, dict) else None
            allowed_price_ids = {
                plan.id for name, plan in billing_plans.SUBSCRIPTION_PLANS.items() if name != "free" and plan.id
            }
            if (
                any(not isinstance(value, str) or not value.strip()
                    for value in (user_id, subscription_id, price_id))
                or "/" in user_id
                or price_id not in allowed_price_ids
                or metadata_user_id != user_id
            ):
                raise HTTPException(status_code=400, detail="Invalid subscription references")

            def persist_entitlement():
                # বাংলা: sync SDK discovery/write দুটোই worker-এ; update fail হলে ack নয়।
                db = get_firestore_client()
                if db is None:
                    raise RuntimeError("Subscription store unavailable")
                # বাংলা: additive credit নয়, একই fields set; ambiguous timeout/replay safe।
                db.collection("admin_users").document(user_id).update(
                    {
                        "subscription_status": "active",
                        "subscription_id": subscription_id,
                        "plan_id": price_id,
                    }
                )

            try:
                await run_in_threadpool(persist_entitlement)
                # বাংলা মন্তব্য (#3015): entitlement-এর সাথে auth app_metadata.tier-ও লেখা
                # বাধ্যতামূলক — reader (edge admin dashboard) এই মানই পড়ে; ব্যর্থ হলে
                # একই 503-retry চুক্তি (নীরব fallback নয়)।
                tier = tier_metadata_writer.tier_from_price_id(price_id)
                if tier is None:
                    logger.error(
                        "Subscription persisted but tier unresolved for price %s — "
                        "app_metadata.tier not written",
                        price_id,
                    )
                else:
                    await tier_metadata_writer.write_user_tier(
                        user_id, tier, source="stripe-checkout"
                    )
            except Exception:
                # বাংলা: provider-এর durable retry চালু রাখতে non2xx; storage detail নয়।
                logger.error("Subscription persistence failed; webhook delivery must retry")
                raise HTTPException(
                    status_code=503,
                    detail="Subscription persistence unavailable; retry delivery",
                ) from None

            try:
                from core.observability.posthog_client import posthog_client

                posthog_client.capture(
                    distinct_id=user_id,
                    event="subscription_completed",
                    properties={"subscription_id": subscription_id, "price_id": price_id},
                )
            except Exception:
                # বাংলা: durable entitlement সফল হলে optional telemetry retry বাধাবে না।
                logger.debug("PostHog subscription capture unavailable")

        elif event["type"] in (
            "customer.subscription.updated", "customer.subscription.deleted"
        ):
            # বাংলা মন্তব্য (#3015): cancellation/downgrade reverse-write —
            # subscription_data.metadata থেকে user_id, items price থেকে নতুন tier।
            data = event.get("data")
            subscription = data.get("object") if isinstance(data, dict) else None
            if not isinstance(subscription, dict):
                raise HTTPException(status_code=400, detail="Invalid subscription event")
            event_user_id = tier_metadata_writer.subscription_user_id(subscription)
            tier_rule = tier_metadata_writer.tier_for_subscription_event(subscription)
            if event_user_id is None:
                # বাংলা: পুরনো subscription-এ metadata না থাকতে পারে — skip+log;
                # non2xx দিলে Stripe চিরকাল retry করত কোনো অগ্রগতি ছাড়াই।
                logger.warning(
                    "Subscription event %s missing resolvable user_id — tier reverse-write skipped",
                    event["type"],
                )
            elif tier_rule is None:
                logger.info(
                    "Subscription event %s: no tier change rule matched — skip",
                    event["type"],
                )
            else:
                tier, reason = tier_rule
                try:
                    await tier_metadata_writer.write_user_tier(
                        event_user_id, tier, source=f"stripe-{reason}"
                    )
                except Exception:
                    # বাংলা: reverse-write ব্যর্থ হলেও durable retry চালু রাখতে non2xx।
                    logger.error("Tier reverse-write failed; webhook delivery must retry")
                    raise HTTPException(
                        status_code=503,
                        detail="Tier persistence unavailable; retry delivery",
                    ) from None

    except HTTPException:
        # বাংলা মন্তব্য: validation/404-এর intentional HTTP contract broad catch ঢাকবে না।
        raise
    except StaleDataError as e:
        logger.critical(
            f"Concurrency Failure on Webhook for user {user_id}. Requires manual intervention."
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transaction conflict. Please contact support.",
        ) from e
    except Exception as e:
        logger.error(f"Internal server error during webhook processing: {e!s}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error",
        ) from e

    return {"status": "success"}


# ==========================================
# 🕸️ ROUTE: SSLCommerz Webhook Listener
# ==========================================
@router.post("/webhook/sslcommerz")
async def sslcommerz_webhook_listener(
    request: Request, session: AsyncSession = Depends(get_db_session)
):
    """
    Asynchronously processes local currency MFS payments success logs from SSLCommerz securely.
    """
    val_id = None
    try:
        # বাংলা মন্তব্য: provider IPN form-encoded; existing JSON clients-ও সমর্থিত।
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        try:
            if content_type == "application/json":
                payload = await request.json()
            elif content_type == "application/x-www-form-urlencoded":
                payload = dict(await request.form())
            else:
                raise ValueError("Unsupported callback encoding")
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(status_code=400, detail="Invalid callback payload") from None
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid callback payload")
        val_id = payload.get("val_id")
        if not isinstance(val_id, str) or not val_id.strip():
            raise HTTPException(status_code=400, detail="Missing val_id")

        # বাংলা: conversion unavailable হলে provider quota/credential I/O-ও খরচ নয়।
        try:
            exchange_rate = Decimal(str(settings.bdt_exchange_rate))
            if not exchange_rate.is_finite() or exchange_rate <= 0:
                raise ValueError("Invalid configured FX")
        except (InvalidOperation, ValueError):
            raise HTTPException(status_code=503, detail="Payment conversion rate unavailable") from None

        verified = await _verify_sslcommerz_transaction(val_id)
        if not verified:
            logger.warning(f"SSLCommerz webhook rejected — val_id {val_id} could not be verified.")
            raise HTTPException(status_code=400, detail="Transaction could not be verified.")

        if verified.get("val_id") != val_id or verified.get("currency") != "BDT":
            raise HTTPException(status_code=400, detail="Invalid verified BDT transaction")
        user_id = verified.get("value_a")
        if not isinstance(user_id, str) or not user_id.strip():
            raise HTTPException(
                status_code=400,
                detail="Missing user reference in verified transaction.",
            )

        raw_amount = verified.get("amount")
        try:
            if not isinstance(raw_amount, (str, int, float)) or isinstance(raw_amount, bool):
                raise ValueError("Invalid amount type")
            amount_bdt = Decimal(str(raw_amount))
            # বাংলা মন্তব্য: BDT পয়সা ২ ঘর; wallet Numeric(10,6)-এ explicit half-even।
            if (
                not amount_bdt.is_finite()
                or amount_bdt <= 0
                or amount_bdt != amount_bdt.quantize(Decimal("0.01"))
            ):
                raise ValueError("Invalid BDT amount")
        except (InvalidOperation, ValueError):
            raise HTTPException(status_code=400, detail="Invalid verified BDT amount") from None
        try:
            amount_usd = (amount_bdt * exchange_rate).quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)
            if amount_usd <= 0:
                raise ValueError("Below wallet precision")
        except (InvalidOperation, ValueError):
            raise HTTPException(status_code=400, detail="Amount outside wallet precision") from None

        # idempotency check: `val_id` has unique mapping to `transaction_id` in ledger for SSLCommerz
        async with session.begin():
            # বাংলা মন্তব্য: Race condition প্রতিরোধ - wallet row lock করা
            # SELECT ... FOR UPDATE ব্যবহার করে concurrent request গুলো serialize হবে

            # প্রথমে wallet row lock করা (FOR UPDATE)
            result = await session.execute(
                select(UserWallet)
                .where(UserWallet.user_id == user_id)
                .with_for_update(nowait=False)
            )
            wallet = result.scalars().first()

            if not wallet:
                logger.error(f"Wallet not found for user: {user_id} during SSLCommerz top-up.")
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="User wallet not found",
                )

            # বাংলা মন্তব্য: Idempotency check - একই val_id দিয়ে দুইবার credit হবে না
            # এখন wallet lock করা আছে, তাই এই check atomic
            existing_tx = await session.execute(
                select(TransactionLedgerEntry).where(
                    TransactionLedgerEntry.transaction_id == val_id
                )
            )
            if existing_tx.scalars().first():
                logger.info(
                    f"SSLCommerz transaction val_id {val_id} already processed. Returning idempotent success."
                )
                return {
                    "status": "processed",
                    "message": "Transaction already credited via SSLCommerz.",
                }

            wallet.balance_usd += amount_usd

            entry = TransactionLedgerEntry(
                transaction_id=val_id,  # transaction_id হিসেবে val_id ব্যবহার করা হচ্ছে ইউনিকনেস নিশ্চিত করতে
                user_id=user_id,
                amount_usd=amount_usd,
                transaction_type="topup",
                description=f"Fund deposit via SSLCommerz (Tk.{amount_bdt} MFS, val_id: {val_id})",
            )
            session.add(entry)

        return {
            "status": "processed",
            "message": f"Successfully credited ${amount_usd} (BDT {amount_bdt}) via SSLCommerz.",
        }

    except StaleDataError as e:
        logger.critical(f"Concurrency Failure on SSLCommerz Webhook for val_id {val_id}.")
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Transaction conflict."
        ) from e
    except HTTPException:
        raise
    except Exception as e:
        logger.error("SSLCommerz webhook processing failed ({})", type(e).__name__)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error",
        ) from e


class TopUpRequest(BaseModel):
    amount_usd: float
    payment_method: str = "stripe"


get_balance = get_wallet_balance


# ==========================================
# 📊 ROUTE: Cost Analytics (CostDashboard feed)
# ==========================================
@router.get("/analytics")
async def get_billing_analytics(
    token_payload: dict = Depends(get_current_user_token),
):
    """বাংলা: CostDashboard.tsx-এর প্রাথমিক ডেটা সোর্স।

    FIX (API-contract audit): ফ্রন্টএন্ড দীর্ঘদিন GET /api/billing/analytics
    কল করছিল কিন্তু এন্ডপয়েন্টটি ছিলই না → 404 → পেজ 'Error loading cost
    metrics' দেখাত। ``total_spent`` সত্যিকারের মান (cost_guard Redis কাউন্টার
    aggregate); বাকি ফিল্ডগুলো এখন ইচ্ছাকৃত 0 — ফ্রন্টএন্ডের `||` ডিফল্ট
    fallback ব্যবহার করবে। ভবিষ্যতে usage_metrics/cost_auditor দিয়ে সমৃদ্ধ
    করা যাবে।
    """
    from api.routes.realtime_dashboard import aggregate_cost_guard_spend

    total_spent, breakdown = await aggregate_cost_guard_spend()
    return {
        "total_spent": total_spent,
        "total_saved": 0.0,
        "cached_queries": 0,
        "free_tier_pct": 0.0,
        "provider_breakdown": breakdown,
    }
