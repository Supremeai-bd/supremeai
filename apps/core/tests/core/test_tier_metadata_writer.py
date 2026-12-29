"""Tier metadata writer guard-tests (#3015).

বাংলা: #3015 — checkout/webhook success-path-এ ``app_metadata.tier`` writer এর
চুক্তি-টেস্ট। Reader চুক্তি: ``adminRealData.ts mapAuthUser`` → ``app.tier`` পড়ে
(TIERS = Free/Pro/Enterprise); writer read-merge-write নিশ্চিত করবে যে
role/telegram-এর মতো বিদ্যমান metadata কী কখনো উধাও হয় না।
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from core.services.billing import tier_metadata_writer


class FakeAuthAdmin:
    """বাংলা: GoTrue admin ফেক — read-merge-write চুক্তি যাচাইয়ের জন্য।"""

    def __init__(self, app_metadata):
        self.app_metadata = dict(app_metadata)
        self.updated_with = None

    def get_user_by_id(self, user_id):
        return SimpleNamespace(user=SimpleNamespace(app_metadata=self.app_metadata))

    def update_user_by_id(self, user_id, payload):
        self.updated_with = payload


@pytest.fixture
def fake_supabase(monkeypatch):
    """বাংলা: core.database.supabase_client.db singleton ফেক দিয়ে replace।

    writer প্রতি কলে module attribute থেকে ``db`` পড়ে — তাই import-path-নিরপেক্ষ
    (dual-copy namespace-ও একই singleton module)।
    """
    from core.database import supabase_client as supabase_module

    holder = {}

    def install(app_metadata, client_initialized=True):
        admin = FakeAuthAdmin(app_metadata)
        # বাংলা: GoTrue চুক্তি = db.client.auth.admin — writer ঠিক এই পথেই পড়ে।
        client = SimpleNamespace(auth=SimpleNamespace(admin=admin)) if client_initialized else None
        fake_db = SimpleNamespace(client=client)
        monkeypatch.setattr(supabase_module, "db", fake_db, raising=False)
        holder["admin"] = admin
        return admin

    return holder, install


class TestCanonicalTier:
    """বাংলা: capitalized TIERS চুক্তি — edge reader এই রূপই প্রত্যাশা করে।"""

    def test_known_variants_normalize(self):
        assert tier_metadata_writer.canonical_tier("pro") == "Pro"
        assert tier_metadata_writer.canonical_tier("PRO") == "Pro"
        assert tier_metadata_writer.canonical_tier(" enterprise ") == "Enterprise"
        assert tier_metadata_writer.canonical_tier("Free") == "Free"

    def test_unknown_returns_none_not_fake_tier(self):
        assert tier_metadata_writer.canonical_tier("ultimate") is None
        assert tier_metadata_writer.canonical_tier("") is None
        assert tier_metadata_writer.canonical_tier(None) is None
        assert tier_metadata_writer.canonical_tier(123) is None


class TestTierFromPriceId:
    """বাংলা: price→tier ম্যাপ একমাত্র SSOT checkout-catalog থেকে — নতুন hardcode নয়।"""

    def test_catalog_prices_map(self):
        assert tier_metadata_writer.tier_from_price_id("price_pro_monthly") == "Pro"
        assert tier_metadata_writer.tier_from_price_id("price_enterprise_monthly") == "Enterprise"
        assert tier_metadata_writer.tier_from_price_id("price_free") == "Free"

    def test_unknown_price_returns_none(self):
        assert tier_metadata_writer.tier_from_price_id("price_unknown_tier") is None
        assert tier_metadata_writer.tier_from_price_id("") is None
        assert tier_metadata_writer.tier_from_price_id(None) is None


class TestSubscriptionEventRules:
    """বাংলা: cancellation/downgrade reverse-write নিয়ম (বিশুদ্ধ ফাংশন)।"""

    def test_subscription_user_id_from_metadata(self):
        sub = {"metadata": {"user_id": "user-123"}}
        assert tier_metadata_writer.subscription_user_id(sub) == "user-123"

    def test_subscription_user_id_missing(self):
        assert tier_metadata_writer.subscription_user_id({}) is None
        assert tier_metadata_writer.subscription_user_id({"metadata": {}}) is None
        assert tier_metadata_writer.subscription_user_id({"metadata": {"user_id": "  "}}) is None

    def test_canceled_subscription_maps_free(self):
        sub = {"status": "canceled", "items": {"data": [{"price": {"id": "price_pro_monthly"}}]}}
        assert tier_metadata_writer.tier_for_subscription_event(sub) == ("Free", "canceled")

    def test_active_subscription_maps_catalog_price(self):
        sub = {"status": "active", "items": {"data": [{"price": {"id": "price_pro_monthly"}}]}}
        assert tier_metadata_writer.tier_for_subscription_event(sub) == ("Pro", "price_change")

    def test_unknown_price_or_shape_skips(self):
        assert tier_metadata_writer.tier_for_subscription_event(
            {"status": "active", "items": {"data": [{"price": {"id": "price_unknown_tier"}}]}}
        ) is None
        assert tier_metadata_writer.tier_for_subscription_event("not-a-dict") is None
        assert tier_metadata_writer.tier_for_subscription_event({"status": "past_due"}) is None


class TestWriteUserTier:
    """বাংলা: read-merge-write চুক্তি — linking.write_link ক্যানোনিকাল নিয়ম।"""

    def test_merges_preserving_existing_keys(self, fake_supabase):
        _, install = fake_supabase
        admin = install({"role": "admin", "telegram": {"chat_id": 1}})
        written = asyncio.run(
            tier_metadata_writer.write_user_tier("user-1", "pro", source="stripe-checkout")
        )
        assert written == "Pro"
        payload = admin.updated_with["app_metadata"]
        assert payload["role"] == "admin"
        assert payload["telegram"] == {"chat_id": 1}
        assert payload["tier"] == "Pro"
        assert payload["tier_source"] == "stripe-checkout"
        assert payload["tier_updated_at"]

    def test_overwrites_stale_tier_value(self, fake_supabase):
        _, install = fake_supabase
        admin = install({"tier": "Free", "plan": "pro"})
        written = asyncio.run(
            tier_metadata_writer.write_user_tier("user-1", "Enterprise", source="test")
        )
        assert written == "Enterprise"
        assert admin.updated_with["app_metadata"]["tier"] == "Enterprise"

    def test_empty_metadata_starts_fresh(self, fake_supabase):
        _, install = fake_supabase
        admin = install({})
        asyncio.run(
            tier_metadata_writer.write_user_tier("user-1", "Pro", source="test")
        )
        assert admin.updated_with["app_metadata"]["tier"] == "Pro"

    def test_raises_on_unknown_tier_value(self, fake_supabase):
        _, install = fake_supabase
        install({})
        with pytest.raises(tier_metadata_writer.TierWriteUnavailable):
            asyncio.run(
                tier_metadata_writer.write_user_tier("user-1", "gold", source="test")
            )

    def test_raises_on_blank_user_id(self, fake_supabase):
        _, install = fake_supabase
        install({})
        with pytest.raises(tier_metadata_writer.TierWriteUnavailable):
            asyncio.run(
                tier_metadata_writer.write_user_tier("  ", "Pro", source="test")
            )

    def test_raises_when_supabase_uninitialized(self, fake_supabase):
        _, install = fake_supabase
        install({}, client_initialized=False)
        with pytest.raises(tier_metadata_writer.TierWriteUnavailable):
            asyncio.run(
                tier_metadata_writer.write_user_tier("user-1", "Pro", source="test")
            )
