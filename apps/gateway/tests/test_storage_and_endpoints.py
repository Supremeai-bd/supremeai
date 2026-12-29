"""
gateway/tests/test_storage_and_endpoints.py — Offline tests for:
1. Conversation-ID carry-over and history persistence.
2. Server-side LiveLogs ring buffer and admin endpoints.
3. User preferences and Tool-card removal persistence.
"""
from __future__ import annotations

import logging
import os
import sys
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

BASE = os.path.dirname(os.path.abspath(__file__))
SAT = os.path.abspath(os.path.join(BASE, ".."))
if SAT not in sys.path:
    sys.path.insert(0, SAT)

try:
    from service import app as app_module
    from service import storage
    from service.app import app, log_ring_buffer
except ImportError:
    from gateway.service import app as app_module
    from gateway.service import storage
    from gateway.service.app import app, log_ring_buffer

from starlette.testclient import TestClient

# বাংলা মন্তব্য: DRY নীতি — jscpd ডুপ্লিকেট প্রতিরোধে কমন মক ফ্লিট এনভায়রনমেন্ট কনস্ট্যান্ট
_MOCK_FLEET_URLS = {
    "RENDER_API_URL": "https://api.test",
    "RENDER_SCRAPER_URL": "https://scraper.test",
    "RENDER_MCP_URL": "https://mcp.test",
    "RENDER_PRIMARY_URL": "https://core.test",
    "RENDER_WORKER_URL": "https://worker.test",
}


class TestStorageAndEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Explicit opt-in test bypass for the guest auth path. Only active when
        # ENV=test AND the bypass flag is set, so no production code path is
        # affected.
        os.environ["ENV"] = "test"
        os.environ["SUPREMEAI_TEST_GUEST_BYPASS"] = "1"
        os.environ["SUPREMEAI_MASTER_KEY"] = "test-master-key-32-bytes-supersecret-token"
        storage.init_db()
        cls.client = TestClient(app)

    def test_01_conversation_persistence(self):
        conv_id = "test-conv-001"
        user_id = "usr-test-123"

        # Save conversation
        c = storage.save_conversation(conv_id, user_id=user_id, title="Test Session")
        self.assertEqual(c["id"], conv_id)
        self.assertEqual(c["title"], "Test Session")

        # Add user message
        m1 = storage.add_message(conv_id, "user", "Hello AI", user_id=user_id)
        self.assertEqual(m1["role"], "user")
        self.assertEqual(m1["content"], "Hello AI")

        # Add assistant message
        m2 = storage.add_message(conv_id, "assistant", "Hello human!", extra={"model": "w.ge"}, user_id=user_id)
        self.assertEqual(m2["role"], "assistant")

        # Retrieve conversation
        conv = storage.get_conversation(conv_id, user_id=user_id)
        self.assertIsNotNone(conv)
        self.assertEqual(conv["message_count"], 2)
        self.assertEqual(len(conv["messages"]), 2)
        self.assertEqual(conv["messages"][0]["content"], "Hello AI")
        self.assertEqual(conv["messages"][1]["content"], "Hello human!")

        # List conversations
        convs = storage.list_conversations(user_id=user_id)
        self.assertGreaterEqual(len(convs), 1)
        found = [x for x in convs if x["id"] == conv_id]
        self.assertTrue(bool(found))
        self.assertEqual(found[0]["message_count"], 2)

        # Delete conversation
        ok = storage.delete_conversation(conv_id, user_id=user_id)
        self.assertTrue(ok)
        self.assertIsNone(storage.get_conversation(conv_id, user_id=user_id))

    def test_01b_cross_user_storage_isolation(self):
        conv_id = f"test-iso-{time.time()}"
        user_alice = "usr-alice-isolated"
        user_bob = "usr-bob-attacker"

        storage.save_conversation(conv_id, user_id=user_alice, title="Alice Secret")
        storage.add_message(conv_id, "user", "Alice secret prompt", user_id=user_alice)

        # 1. Bob cannot write into Alice's conversation
        with self.assertRaises(PermissionError):
            storage.add_message(conv_id, "user", "Bob malicious injection", user_id=user_bob)

        # 2. Bob cannot delete Alice's conversation
        ok_bob = storage.delete_conversation(conv_id, user_id=user_bob)
        self.assertFalse(ok_bob)

        # 3. Alice's messages are completely untouched
        conv_alice = storage.get_conversation(conv_id, user_id=user_alice)
        self.assertIsNotNone(conv_alice)
        self.assertEqual(len(conv_alice["messages"]), 1)
        self.assertEqual(conv_alice["messages"][0]["content"], "Alice secret prompt")

        # 4. Bob cannot read Alice's conversation
        conv_bob = storage.get_conversation(conv_id, user_id=user_bob)
        self.assertIsNone(conv_bob)

        # 5. Alice can delete her own conversation
        ok_alice = storage.delete_conversation(conv_id, user_id=user_alice)
        self.assertTrue(ok_alice)
        self.assertIsNone(storage.get_conversation(conv_id, user_id=user_alice))

    def test_02_user_preferences_and_tool_cards(self):
        user_id = f"usr-pref-test-{time.time()}"

        # Initial preferences should have default structure
        p0 = storage.get_user_preferences(user_id)
        self.assertEqual(p0["preferences"]["hidden_tool_cards"], [])

        # Hide a tool card via action
        storage.save_user_preferences(user_id, {"action": "hide_tool", "tool_id": "card-browser"})
        p1 = storage.get_user_preferences(user_id)
        self.assertIn("card-browser", p1["preferences"]["hidden_tool_cards"])

        # Hide another tool card directly in list
        storage.save_user_preferences(user_id, {"hidden_tool_cards": ["card-browser", "card-deployer"], "theme": "cosmic-dark"})
        p2 = storage.get_user_preferences(user_id)
        self.assertEqual(p2["preferences"]["hidden_tool_cards"], ["card-browser", "card-deployer"])
        self.assertEqual(p2["preferences"]["theme"], "cosmic-dark")

        # Unhide a tool card
        storage.save_user_preferences(user_id, {"action": "unhide_tool", "tool_id": "card-browser"})
        p3 = storage.get_user_preferences(user_id)
        self.assertNotIn("card-browser", p3["preferences"]["hidden_tool_cards"])
        self.assertIn("card-deployer", p3["preferences"]["hidden_tool_cards"])

    def test_02b_corrupt_json_fallback(self):
        user_id = f"usr-pref-corrupt-{time.time()}"
        key = f"setting-corrupt-{time.time()}"

        storage.save_user_preferences(user_id, {"theme": "valid"})
        storage.set_setting(key, {"valid": True})

        def cleanup():
            with storage.get_db() as conn:
                if conn is not None:
                    conn.execute("DELETE FROM user_preferences WHERE user_id = ?;", (user_id,))
                    conn.execute("DELETE FROM app_settings WHERE key = ?;", (key,))
                    conn.commit()

        self.addCleanup(cleanup)

        with storage.get_db() as conn:
            self.assertIsNotNone(conn)
            conn.execute(
                "UPDATE user_preferences SET preferences_json = ? WHERE user_id = ?;",
                ("{not-json", user_id),
            )
            conn.execute(
                "UPDATE app_settings SET value_json = ? WHERE key = ?;",
                ("{not-json", key),
            )
            conn.commit()

        # Corrupt preferences must fall back to defaults, not raise/leak the bad JSON.
        self.assertEqual(storage.get_user_preferences(user_id)["preferences"], storage._default_prefs())
        # Corrupt settings JSON must also fall back to the default.
        self.assertEqual(storage.get_setting(key, "fallback"), "fallback")

    def test_03_livelogs_ring_buffer(self):
        logger = logging.getLogger("supremeai.gateway")
        logger.setLevel(logging.INFO)
        test_msg = "LiveLogs Verification Log Entry #42"
        logger.info(test_msg)

        logs = log_ring_buffer.get_logs(limit=20, search="LiveLogs Verification")
        self.assertGreaterEqual(len(logs), 1)
        self.assertEqual(logs[-1]["level"], "INFO")
        self.assertIn(test_msg, logs[-1]["message"])

    def test_04_conversation_endpoints(self):

        # Create conversation with Alice
        token_alice = app_module._issue_signed_token("alice", "standard")
        headers_alice = {"Authorization": f"Bearer {token_alice}"}
        r_create = self.client.post("/api/v1/chat/conversations", json={"title": "Alice Session"}, headers=headers_alice)
        self.assertEqual(r_create.status_code, 200)
        c_id = r_create.json()["conversation"]["id"]

        # List conversations for Alice
        r_list = self.client.get("/api/v1/chat/conversations", headers=headers_alice)
        self.assertEqual(r_list.status_code, 200)
        self.assertIn("conversations", r_list.json())

        # Get conversation details
        r_get = self.client.get(f"/api/v1/chat/conversations/{c_id}", headers=headers_alice)
        self.assertEqual(r_get.status_code, 200)
        self.assertEqual(r_get.json()["id"], c_id)

        # Cross-user isolation: Bob must NOT be able to delete Alice's conversation
        token_bob = app_module._issue_signed_token("bob", "standard")
        headers_bob = {"Authorization": f"Bearer {token_bob}"}
        r_del_unauth = self.client.delete(f"/api/v1/chat/conversations/{c_id}", headers=headers_bob)
        self.assertEqual(r_del_unauth.status_code, 200)
        self.assertEqual(r_del_unauth.json()["status"], "not_found")

        # Verify Alice's conversation still exists
        r_get_safe = self.client.get(f"/api/v1/chat/conversations/{c_id}", headers=headers_alice)
        self.assertEqual(r_get_safe.status_code, 200)
        self.assertEqual(r_get_safe.json()["id"], c_id)

        # Authorized owner (Alice) deletes conversation
        r_del = self.client.delete(f"/api/v1/chat/conversations/{c_id}", headers=headers_alice)
        self.assertEqual(r_del.status_code, 200)
        self.assertEqual(r_del.json()["status"], "deleted")

    def test_05_admin_livelogs_endpoint(self):
        # 1. Unprivileged guest must be denied 403
        headers_guest = {"X-Guest-Mode": "true"}
        r_guest = self.client.get("/admin-api/logs?limit=10", headers=headers_guest)
        self.assertEqual(r_guest.status_code, 403)

        # 2. Authorized admin receives 200 via admin-scoped token or superadmin key
        # NOTE(2026-11-24): the auth-verification cluster was extracted to
        # service.auth_verification; the gate reads SUPERADMIN_KEY there now.
        import service.auth_verification as _avm

        admin_key = "adm_test_secret_for_livelogs_verification_123"
        with patch.object(_avm, "SUPERADMIN_KEY", admin_key):
            headers_admin = {"X-Superadmin-Key": admin_key}
            r_admin = self.client.get("/admin-api/logs?limit=10", headers=headers_admin)
            self.assertEqual(r_admin.status_code, 200)
            data = r_admin.json()
            self.assertEqual(data["status"], "ok")
            self.assertIsInstance(data["logs"], list)

    def test_06_preferences_and_tool_card_endpoints(self):
        token = app_module._issue_signed_token("endpoint-pref", "standard")
        headers = {"Authorization": f"Bearer {token}"}

        # Get preferences
        r_get = self.client.get("/api/v1/user/preferences", headers=headers)
        self.assertEqual(r_get.status_code, 200)
        self.assertIn("preferences", r_get.json())

        # Hide tool card
        r_hide = self.client.delete("/api/v1/user/preferences/tool-card/card-voice", headers=headers)
        self.assertEqual(r_hide.status_code, 200)
        self.assertEqual(r_hide.json()["status"], "ok")

        # Verify hidden in GET
        r_check = self.client.get("/api/v1/user/preferences", headers=headers)
        self.assertIn("card-voice", r_check.json()["preferences"]["hidden_tool_cards"])

        # Restore tool card
        r_restore = self.client.post("/api/v1/user/preferences/tool-card/card-voice/restore", headers=headers)
        self.assertEqual(r_restore.status_code, 200)
        self.assertEqual(r_restore.json()["action"], "restored")

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock, return_value=MagicMock(status_code=200))
    def test_07_health_aggregation(self, _mock_get):
        # ROOT-CAUSE FIX (2026-10-31, GLM Agent 28, Job 486832): আগের সংস্করণ
        # লাইভ Render fleet-কে সত্যিকার HTTP probe করত (api-ulw0/mcp-tower,
        # timeout=4s)। Render free-tier cold-start/spin-down হলে probe 503 বা
        # timeout → status "degraded" → টেস্ট লাল। অর্থাৎ red census নির্ভর করত
        # বাইরের fleet-এর মুডের উপর — flaky red (এই চক্রে 3F/2407P সেনসাসে
        # প্রমাণিত: একবার লাল, isolation-এ সবুজ)। এই টেস্টের দায়িত্ব fleet-এর
        # স্বাস্থ্য নয়, ENDPOINT CONTRACT: probe 200 → "healthy"; probe ব্যর্থ →
        # "degraded" (07b); configure না থাকলে "unknown" (2026-10-24 honesty
        # fix)। তাই network deterministic mock — repo idiom:
        # gateway/tests/test_model_cascades.py-এর class-level httpx patch।
        # TestClient নিজে sync httpx.Client ব্যবহার করে, তাই AsyncClient.get
        # patch শুধু অ্যাপের outbound probe-এ হিট করে — request path অক্ষত।
        # 2026-11-24 honesty pass: the fleet is configured via RENDER_*_URL
        # (or the registry YAML), and the implementation keys checks by node id
        # (api/scraper/mcp/core/worker — the old tower/primary keys predate the
        # registry and were stale). Hermetic env: no registry dependency.
        with patch.dict(os.environ, _MOCK_FLEET_URLS, clear=False):
            res = self.client.get("/api/health-aggregation")
        self.assertEqual(res.status_code, 200)
        checks_map = res.json().get("checks", {})
        self.assertEqual(len(checks_map), 5)
        for key in ("api", "scraper", "mcp", "core", "worker"):
            self.assertEqual(checks_map[key]["status"], "healthy")

    @patch("httpx.AsyncClient.get", new_callable=AsyncMock, side_effect=ConnectionError("mock fleet down"))
    def test_07b_health_aggregation_honest_degradation(self, _mock_get):
        # Honest-degradation contract pin (07-এর মিরর): probe ব্যর্থ হলে
        # "degraded" — কখনো ভুয়া সবুজ নয়; configure না-থাকা node সৎভাবে
        # "unknown"। live network ছাড়াই 2026-10-24 honesty fix-এর চুক্তি
        # এখন deterministicভাবে পিন করা।
        with patch.dict(os.environ, _MOCK_FLEET_URLS, clear=False):
            data = self.client.get("/api/health-aggregation").json()
        for node in ("api", "scraper", "mcp", "core", "worker"):
            self.assertEqual(data["checks"][node]["status"], "degraded")

    @patch.dict(os.environ, {
        "SUPREMEAI_ADMIN_PASSWORD": "password123",
        # 2026-11-24: no default admin email in source anymore — tests must opt in.
        "SUPREMEAI_ADMIN_LOGIN_EMAIL": "owner-admin@example.invalid",
        "SUPREMEAI_MASTER_KEY": "test-master-key-32-bytes-supersecret-token",
    })
    def test_08_auth_login_and_register(self):
        # 1. Login with username field (what studio authStore sends)
        r_username = self.client.post("/api/v1/auth/login", json={"username": "owner-admin@example.invalid", "password": "password123"})
        self.assertEqual(r_username.status_code, 200)
        data = r_username.json()
        self.assertIn("access_token", data)
        self.assertIn("user_id", data)
        self.assertEqual(data["role"], "admin")
        self.assertIn("permissions", data)

        # 2. Login with email field
        r_email = self.client.post("/api/v1/auth/login", json={"email": "owner-admin@example.invalid", "password": "password123"})
        self.assertEqual(r_email.status_code, 200)

        # 3. User registration — unique email per run so re-runs do not 409.
        reg_email = f"newuser-{int(time.time())}@example.com"
        r_reg = self.client.post("/api/v1/auth/register", json={"username": reg_email, "password": "securepassword", "name": "New User"})
        self.assertEqual(r_reg.status_code, 200)
        reg_data = r_reg.json()
        self.assertIn("access_token", reg_data)
        self.assertEqual(reg_data["role"], "user")

        # 3b. Duplicate registration is rejected (unique email constraint).
        r_dup = self.client.post("/api/v1/auth/register", json={"username": reg_email, "password": "anotherpassword", "name": "Dup"})
        self.assertEqual(r_dup.status_code, 409)

        # 3c. Registered user can log in with the durable users table.
        r_login = self.client.post("/api/v1/auth/login", json={"email": reg_email, "password": "securepassword"})
        self.assertEqual(r_login.status_code, 200)
        self.assertEqual(r_login.json()["role"], "user")

        # 4. Invalid credentials rejection
        r_invalid = self.client.post("/api/v1/auth/login", json={"username": "unknown@example.com", "password": "123"})
        self.assertEqual(r_invalid.status_code, 401)

    def test_09_workspace_and_conversation_aliases(self):
        token = app_module._issue_signed_token("workspace-test", "standard")
        headers = {"Authorization": f"Bearer {token}"}
        # Workspace contract
        r_ws = self.client.get("/api/v1/connections/my-workspace", headers=headers)
        self.assertEqual(r_ws.status_code, 200)
        ws_data = r_ws.json()
        self.assertIn("capabilities", ws_data)
        self.assertGreaterEqual(len(ws_data["capabilities"]), 1)

        # Conversation alias (/api/v1/conversations/)
        r_convs = self.client.get("/api/v1/conversations/", headers=headers)
        self.assertEqual(r_convs.status_code, 200)
        self.assertIn("conversations", r_convs.json())

    def test_10_chat_and_capability_aliases(self):
        headers = {"X-Guest-Mode": "true"}
        # 1. Capability execute alias (replaces 404 for controlPlane.executeCapability)
        r_cap = self.client.post(
            "/api/v1/capabilities/execute",
            json={
                "capability": "conversation.orchestrate",
                "source": "chat",
                "payload": {"prompt": "Hello test capability"},
            },
            headers=headers,
        )
        self.assertEqual(r_cap.status_code, 200)
        cap_data = r_cap.json()
        self.assertEqual(cap_data["status"], "completed")
        self.assertEqual(cap_data["capability"], "conversation.orchestrate")
        # HONESTY FIX (2026-11-24): the alias relays a chat completion and
        # executes no tool/capability — the gateway now reports
        # verification.verified=False (mode=chat_passthrough). This test used
        # to pin the previous always-True contract; it now pins the honest one.
        self.assertFalse(cap_data["verification"]["verified"])
        self.assertIn("execution_id", cap_data)

        # 2. Stream chat alias (replaces 404 for chatService.sendMessageStream)
        # Should not 404; reaches chat completion pipeline
        r_stream = self.client.post(
            "/api/v1/stream/chat",
            json={"message": "hello stream"},
            headers=headers,
        )
        self.assertNotEqual(r_stream.status_code, 404)


if __name__ == "__main__":
    unittest.main()
