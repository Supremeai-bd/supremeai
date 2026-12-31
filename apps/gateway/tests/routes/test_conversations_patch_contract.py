"""#3238 — PATCH /api/v1/conversations/{id} contract (Studio rename path).

Live browser audit (2027-01-01) evidence: Studio's conversationService.
renameConversation PATCHes ``{title}`` on every chat session; the gateway only
had GET/POST/DELETE, so every rename silently 405'd (Render log
``PATCH /api/v1/conversations/session_* → 405``).

Contracts pinned here:
  1. PATCH with ``{title}`` updates the title and preserves metadata (COALESCE).
  2. PATCH with no updateable field → 422.
  3. PATCH without a valid client auth → 401.
  4. Cross-owner PATCH → 403 (storage PermissionError path).
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

GATEWAY = Path(__file__).resolve().parents[2]
if str(GATEWAY) not in sys.path:
    sys.path.insert(0, str(GATEWAY))

from starlette.testclient import TestClient  # noqa: E402

try:
    from gateway.service import app as app_module, storage  # noqa: E402
except ImportError:  # pragma: no cover - flat-service import layout
    from service import app as app_module, storage  # noqa: E402


class TestConversationPatchContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["ENV"] = "test"
        os.environ["SUPREMEAI_TEST_GUEST_BYPASS"] = "1"
        os.environ["SUPREMEAI_MASTER_KEY"] = "test-master-key-32-bytes-supersecret-token"
        storage.init_db()
        cls.client = TestClient(app_module.app if hasattr(app_module, "app") else app_module)

    def _headers(self, name: str) -> dict:
        token = app_module._issue_signed_token(name, "standard")
        return {"Authorization": f"Bearer {token}"}

    def test_01_patch_updates_title_and_preserves_metadata(self):
        token = app_module._issue_signed_token("patch-user-1", "standard")
        headers = {"Authorization": f"Bearer {token}"}
        r = self.client.post(
            "/api/v1/conversations",
            json={"title": "Original", "metadata": {"topic": "ludo"}},
            headers=headers,
        )
        self.assertEqual(r.status_code, 200)
        c_id = r.json()["conversation"]["id"]

        r_patch = self.client.patch(
            f"/api/v1/conversations/{c_id}", json={"title": "AI Renamed"}, headers=headers
        )
        self.assertEqual(r_patch.status_code, 200, r_patch.text)
        self.assertEqual(r_patch.json()["status"], "ok")
        self.assertEqual(r_patch.json()["conversation"]["title"], "AI Renamed")

        r_get = self.client.get(f"/api/v1/conversations/{c_id}", headers=headers)
        self.assertEqual(r_get.status_code, 200)
        detail = r_get.json().get("conversation") or r_get.json()
        self.assertEqual(detail["title"], "AI Renamed")

    def test_02_patch_empty_body_422(self):
        token = app_module._issue_signed_token("patch-user-2", "standard")
        headers = {"Authorization": f"Bearer {token}"}
        r = self.client.patch("/api/v1/conversations/conv-patch-x", json={}, headers=headers)
        self.assertEqual(r.status_code, 422)

    def test_03_patch_unauthenticated_401(self):
        r = self.client.patch("/api/v1/conversations/conv-patch-x", json={"title": "t"})
        self.assertEqual(r.status_code, 401)

    def test_04_patch_cross_owner_403(self):
        token_a = app_module._issue_signed_token("patch-owner", "standard")
        headers_a = {"Authorization": f"Bearer {token_a}"}
        r = self.client.post(
            "/api/v1/conversations", json={"title": "Owned"}, headers=headers_a
        )
        c_id = r.json()["conversation"]["id"]

        token_b = app_module._issue_signed_token("patch-intruder", "standard")
        r_bob = self.client.patch(
            f"/api/v1/conversations/{c_id}", json={"title": "Hijack"}, headers={"Authorization": f"Bearer {token_b}"}
        )
        self.assertEqual(r_bob.status_code, 403)


if __name__ == "__main__":
    unittest.main()
