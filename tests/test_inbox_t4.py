"""Stateful-actions T4 tests — Universal Inbox backend (plan §T4).

Pins:
- channel registry statuses derive from REAL env presence (telegram/email),
  ai_chat always live, personal channels honestly `apk_bridge` (OA-007);
- no fake connected states: absent env vars report `not_configured`;
- storage coverage names exactly the channels whose threads aggregate;
- /api/v1/inbox/channels + /api/v1/inbox/conversations: auth required,
  user-scoped aggregation reusing the /conversations/ store (imported, not
  copied), honest empty when the store is unavailable, note field present;
- router registered exactly once in the declarative registry.
"""
from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, ".")
sys.path.insert(0, "core")

from fastapi.testclient import TestClient

from core.services.inbox.registry import channels_with_storage, list_channels, summarize


def _make_app():
    try:
        from api.routes.inbox import router
        from fastapi import FastAPI
    except ImportError:
        from api.routes.inbox import router
        from fastapi import FastAPI

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    return app


def _fake_user():
    return {"sub": "usr_t4", "tenant_id": "t1"}


def _auth(app):
    """FastAPI-র সঠিক offline mechanism: dependency_overrides (decoration-time
    binding হওয়ায় module-attr patching কাজ করে না)।"""
    from api.routes.conversations import verify_token_dependency

    app.dependency_overrides[verify_token_dependency] = _fake_user
    return app


class RegistryTests(unittest.TestCase):
    def test_ai_chat_always_live_with_storage(self):
        with patch.dict("os.environ", {}, clear=False):
            channels = {c["id"]: c for c in list_channels()}
            self.assertEqual(channels["ai_chat"]["status"], "live")
            self.assertTrue(channels["ai_chat"]["has_storage"])

    def test_telegram_follows_env_honestly(self):
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "tok", "ADMIN_TELEGRAM_CHAT_ID": "1"}):
            status = {c["id"]: c for c in list_channels()}["telegram"]["status"]
            self.assertEqual(status, "live")
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "", "ADMIN_TELEGRAM_CHAT_ID": ""}):
            status = {c["id"]: c for c in list_channels()}["telegram"]["status"]
            self.assertEqual(status, "not_configured")

    def test_email_follows_env_honestly(self):
        with patch.dict("os.environ", {"RESEND_API_KEY": "k"}):
            self.assertEqual({c["id"]: c for c in list_channels()}["email"]["status"], "live")
        with patch.dict("os.environ", {"RESEND_API_KEY": ""}):
            self.assertEqual({c["id"]: c for c in list_channels()}["email"]["status"], "not_configured")

    def test_personal_channels_are_apk_bridge_never_faked(self):
        with patch.dict("os.environ", {"RESEND_API_KEY": "k", "TELEGRAM_BOT_TOKEN": "t"}):
            channels = {c["id"]: c for c in list_channels()}
            for cid in ("whatsapp", "messenger", "instagram", "phone"):
                self.assertEqual(channels[cid]["status"], "apk_bridge")
                self.assertFalse(channels[cid]["configured"])
                self.assertIn("APK", channels[cid]["note"])

    def test_storage_coverage_is_ai_chat_only_today(self):
        self.assertEqual(channels_with_storage(), ["ai_chat"])
        summary = summarize()
        self.assertEqual(summary["storage_coverage"], ["ai_chat"])
        self.assertGreaterEqual(summary["live_count"], 1)


class InboxRoutesTests(unittest.TestCase):
    def setUp(self):
        self.app = _auth(_make_app())
        self.client = TestClient(self.app)

    def test_channels_requires_auth(self):
        from api.routes.conversations import verify_token_dependency
        from fastapi import HTTPException

        async def _deny():
            raise HTTPException(status_code=401, detail="Invalid token")

        app = _make_app()
        app.dependency_overrides[verify_token_dependency] = _deny
        client = TestClient(app)
        r = client.get("/api/v1/inbox/channels")
        self.assertEqual(r.status_code, 401)

    def test_channels_endpoint_shape(self):
        r = self.client.get("/api/v1/inbox/channels")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertIn("channels", body)
        self.assertIn("storage_coverage", body)
        self.assertIn("note", body)
        ids = [c["id"] for c in body["channels"]]
        self.assertIn("ai_chat", ids)
        self.assertIn("whatsapp", ids)

    def test_conversations_honest_empty_without_store(self):
        with patch("api.routes.inbox._get_vector_store", return_value=None):
            r = self.client.get("/api/v1/inbox/conversations")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["conversations"], [])
        self.assertEqual(body["storage_coverage"], ["ai_chat"])
        self.assertIn("note", body)

    def test_conversations_aggregate_with_channel_tag(self):
        class _FakeSession(dict):
            pass

        class _FakeStore:
            async def list_conversation_sessions(self, user_id, limit):
                return [
                    {
                        "session_id": "s1",
                        "exchanges": [{"q": "a", "a": "b"}, {"q": "c", "a": "d"}],
                        "created_at": "2026-11-28T00:00:00Z",
                        "updated_at": "2026-11-28T01:00:00Z",
                    }
                ]

        with patch("api.routes.inbox._get_vector_store", return_value=_FakeStore()):
            r = self.client.get("/api/v1/inbox/conversations?limit=5")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(len(body["conversations"]), 1)
        conv = body["conversations"][0]
        self.assertEqual(conv["channel"], "ai_chat")
        self.assertEqual(conv["id"], "s1")
        self.assertEqual(conv["message_count"], 2)


class RouterRegistryTests(unittest.TestCase):
    def test_inbox_registered_exactly_once(self):
        from pathlib import Path

        source = (Path("apps") / "core" / "api" / "routers.py").read_text(encoding="utf-8")
        self.assertEqual(source.count('"path": "api.routes.inbox"'), 1)


if __name__ == "__main__":
    unittest.main()
