import os

from core.monitoring.logging_config import logger
from fastapi import APIRouter, Depends, HTTPException

from api.deps import get_current_user_token

try:
    import stripe
except ImportError:
    # Fallback mock stripe with minimal interface for testing
    class _MockStripe:
        class Checkout:
            class Session:
                @staticmethod
                def create(*args, **kwargs):
                    raise RuntimeError("Stripe not configured")

        class Webhook:
            @staticmethod
            def construct_event(*args, **kwargs):
                raise RuntimeError("Stripe webhook not configured")

    stripe = _MockStripe
from core.config import settings

router = APIRouter(prefix="/payments", tags=["payments"])

from services.billing.billing_plans import CheckoutRequest


@router.post("/checkout")
async def create_checkout_session(
    payload: CheckoutRequest,
    user: dict = Depends(get_current_user_token),
):
    # Issue #1594: manual Authorization-header extraction + duplicate jwt.decode
    # removed. Identity now comes exclusively from the centralized dependency
    # (AuthMiddleware -> api.deps.get_current_user_token), so this endpoint can
    # no longer drift from app-wide auth semantics (revocation checks, algorithm
    # allow-list, secret rotation, test-bypass gating).
    authenticated_user = user.get("sub") or user.get("user_id")
    if not authenticated_user:
        raise HTTPException(status_code=401, detail="Invalid token. Please re-authenticate.")

    if authenticated_user != payload.user_id:
        raise HTTPException(status_code=403, detail="User mismatch")

    try:
        # FINAL-TEST FIX (2026-09-13): SecretStr is always truthy, so the
        # "not configured" branch never ran. Validate the raw key shape instead.
        stripe_key = (
            settings.stripe_api_key.get_secret_value()
            if getattr(settings, "stripe_api_key", None)
            else ""
        )
        if not stripe_key or not stripe_key.startswith(
            ("sk_live_", "sk_test_", "rk_live_", "rk_test_")
        ):
            is_production = os.environ.get("SUPREMEAI_ENV", "local").lower() == "production" or (
                getattr(settings, "env", "local") == "production"
            )
            if is_production:
                logger.critical(
                    "🚨 STRIPE PAYMENT GATEWAY MISCONFIGURED: usable secret key missing in production"
                )
                raise HTTPException(
                    status_code=503,
                    detail="Payment processing unavailable: Stripe not configured",
                )
            logger.warning("Stripe API key not set — returning 503 Service Unavailable (no mock)")
            raise HTTPException(
                status_code=503,
                detail="Stripe not configured. Payment processing unavailable in non-production environments.",
            )

        stripe.api_key = stripe_key
        session = stripe.checkout.Session.create(
            payment_method_types=["card"],
            line_items=[
                {
                    "price": payload.price_id,
                    "quantity": 1,
                }
            ],
            mode="subscription",
            success_url=payload.success_url + "?session_id={CHECKOUT_SESSION_ID}",
            cancel_url=payload.cancel_url,
            client_reference_id=payload.user_id,
            metadata={"price_id": payload.price_id},
        )
        try:
            from core.observability.posthog_client import posthog_client

            posthog_client.capture(
                distinct_id=payload.user_id,
                event="checkout_session_created",
                properties={"price_id": payload.price_id},
            )
        except Exception as exc:
            # বল মনতবয: PostHog তলমটর বযরথ হল চকআউট পরসস আটকান উচত নয়;
            # তব নরব সযলপ ন কর ডবগ লগ কর হল
            logger.debug(f"PostHog checkout capture failed: {exc}")
        return {"status": "success", "session_id": session.id, "url": session.url}
    except HTTPException:
        # বাংলা: নিজের রেইজ করা HTTPException (যেমন 401/403/503 not-configured)
        # generic 500-এ গুটিয়ে ফেলা ঠিক নয় — ক্লায়েন্ট সঠিক status পাওয়ার কথা।
        raise
    except Exception as e:
        logger.error(f"Failed to create Stripe checkout session: {e}")
        # বাংলা মন্তব্য: সিকিউরিটি ইনফরমেশন লিক এড়াতে জেনেরিক এরর মেসেজ রিটার্ন করা হচ্ছে।
        raise HTTPException(
            status_code=500, detail="Payment processing error. Please contact support."
        ) from e


# বাংলা মন্তব্য: সাবস্ক্রিপশন প্ল্যানগুলোর লিস্ট প্রদান করার জন্য এন্ডপয়েন্ট
@router.get("/plans")
async def get_plans():
    from services.billing.billing_plans import SUBSCRIPTION_PLANS

    return {"plans": SUBSCRIPTION_PLANS}


# বাংলা (C.3 2027-01-02): deprecated POST /payments/webhook stub retire করা
# হয়েছে — এটি শুধু signature যাচাই করে success ফেরাত, payment process
# করত না (silent revenue leak)। আসল webhook: POST /api/billing/webhook/stripe
# (billing_api.py)। Stripe-এ এখনো পুরোনো URL থাকলে 404-এ loud fail হবে —
# Dashboard-এর webhook URL canonical-এ বদলান।
