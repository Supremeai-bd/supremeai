"""
gateway/tests/test_capability_relay.py — Offline tests for the wired
``/api/v1/capabilities/execute`` endpoint:

1. When the governed agent-tool surface is on and CORE_API_URL is set, the
   endpoint relays to the CORE capability orchestrator (SSOT for capability
   policy) and reports honestly (mode=core_capability_orchestrator).
2. Core auth/policy decisions (401/403/404) are MIRRORED — a capability core
   rejected must never fall back into executing a chat completion.
3. Transport-level core failure (502/503) falls back to the pre-wiring honest
   chat passthrough (mode=chat_passthrough, verified=False) — no regression
   when core is unreachable.
4. Flag off → passthrough directly, no relay attempted.
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from starlette.testclient import TestClient

BASE = os.path.dirname(os.path.abspath(__file__))
SAT = os.path.abspath(os.path.join(BASE, ".."))
if SAT not in sys.path:
    sys.path.insert(0, SAT)

try:
    from service import app as app_module
    from service.app import app
except ImportError:
    from gateway.service import app as app_module
    from gateway.service.app import app

_HEADERS = {"X-SupremeAI-Key": "test-master-key-32-bytes-supersecret-token"}

_CORE_OK = {
    "execution_id": "exec_core_001",
    "status": "completed",
    "circle": "orchestration",
    "capability": "conversation.orchestrate",
    "data": {"response": "orchestrated by core", "events": []},
    "verification": {"verified": True, "method": "core_policy", "details": {}},
}


def _patch_relay_enabled(core_url="https://core.test"):
    return (
        patch.object(app_module, "_agent_tools_flag", return_value=True),
        patch.object(app_module, "_core_api_base", return_value=core_url),
        patch.object(app_module, "_verify_client_auth", return_value=True),
    )


class CapabilityRelayWiring(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_01_relay_success_uses_core_orchestrator(self):
        forward = AsyncMock(return_value=dict(_CORE_OK))
        p1, p2, p3 = _patch_relay_enabled()
        with p1, p2, p3, patch.object(app_module, "_forward_agent_request", forward):
            r = self.client.post(
                "/api/v1/capabilities/execute",
                json={"capability": "conversation.orchestrate", "payload": {"prompt": "hi"}},
                headers=_HEADERS,
            )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["execution_id"], "exec_core_001")
        self.assertEqual(body["response"], "orchestrated by core")
        self.assertEqual(body["data"]["mode"], "core_capability_orchestrator")
        self.assertTrue(body["verification"]["verified"])
        forward.assert_awaited_once()
        self.assertEqual(forward.await_args.args[1], "/api/v1/capabilities/execute")

    def test_02_core_policy_rejection_is_mirrored_not_bypassed(self):
        forward = AsyncMock(side_effect=HTTPException(status_code=403, detail="Capability rejected"))
        p1, p2, p3 = _patch_relay_enabled()
        with p1, p2, p3, patch.object(app_module, "_forward_agent_request", forward):
            r = self.client.post(
                "/api/v1/capabilities/execute",
                json={"capability": "system.health.read", "payload": {}},
                headers=_HEADERS,
            )
        self.assertEqual(r.status_code, 403)  # core decision surfaced, never bypassed
        forward.assert_awaited_once()

    def test_03_unreachable_core_falls_back_to_honest_passthrough(self):
        forward = AsyncMock(side_effect=HTTPException(status_code=503, detail="core API unreachable"))
        chat = AsyncMock(
            return_value=JSONResponse(
                {"choices": [{"message": {"role": "assistant", "content": "chat fallback"}}]}
            )
        )
        p1, p2, p3 = _patch_relay_enabled()
        with p1, p2, p3, patch.object(app_module, "_forward_agent_request", forward), \
                patch.object(app_module, "_execute_chat_completion", chat):
            r = self.client.post(
                "/api/v1/capabilities/execute",
                json={"capability": "conversation.orchestrate", "payload": {"prompt": "hi"}},
                headers=_HEADERS,
            )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["data"]["mode"], "chat_passthrough")
        self.assertFalse(body["verification"]["verified"])
        forward.assert_awaited_once()

    def test_04_flag_off_never_relays(self):
        forward = AsyncMock()
        with patch.object(app_module, "_agent_tools_flag", return_value=False), \
                patch.object(app_module, "_core_api_base", return_value="https://core.test"), \
                patch.object(app_module, "_verify_client_auth", return_value=True), \
                patch.object(app_module, "_forward_agent_request", forward), \
                patch.object(app_module, "_execute_chat_completion", AsyncMock(
                    return_value=JSONResponse(
                        {"choices": [{"message": {"role": "assistant", "content": "chat"}}]}
                    )
                )):
            r = self.client.post(
                "/api/v1/capabilities/execute",
                json={"capability": "conversation.orchestrate", "payload": {"prompt": "hi"}},
                headers=_HEADERS,
            )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["data"]["mode"], "chat_passthrough")
        forward.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
