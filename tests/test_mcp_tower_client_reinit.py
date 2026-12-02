"""tests/test_mcp_tower_client_reinit.py — #1188 সেশন-মৃত্যু auto-reinit চুক্তি টেস্ট।

বাংলা মন্তব্য:
3-স্তর ভেরিফিকেশনের T3 স্তর — Tower ক্লায়েন্টের নতুন auto-reinit আচরণ নিশ্চিত করে:
  ১. RPC -32001 ("Session not found") → একবার reconnect + একবার পুনঃপ্রচেষ্টা → সফল
  ২. streamable HTTP 404 → একই চুক্তি (Tower-এর recovery contract: action=send-initialize)
  ৩. অন্য এরর (যেমন 429 rate-limited) → কোনো reconnect নয়, মূল এরর সোজা ছোড়া
  ৪. পুনঃপ্রচেষ্টাও ব্যর্থ হলে → মূল সেশন-এররই উপরে ওঠে (নীরব সোয়ালো নয়)
  ৫. একবারের বেশি পুনঃপ্রচেষ্টা নেই (retry-spam নিষিদ্ধ — Rule 18)

সব টেস্ট অফলাইন: নেটওয়ার্ক/HTTP নেই — _send_request ও connect mock করা।
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts" / "agents"))

# বাংলা: মডিউল-লেভেল resolve_mcp_server_url() env চায় — অফলাইন টেস্টে নির্দিষ্ট মান সেট
import os

os.environ.setdefault("MCP_TOWER_URL", "http://tower.test/mcp")

import mcp_tower_client as mtc


class _ClientHarness(mtc.McpTowerClient):
    """call_tool-চুক্তি পরীক্ষার জন্য নেটওয়ার্কমুক্ত ক্লায়েন্ট।"""

    def __init__(self):
        super().__init__(server_url="http://tower.test", verbose=False)
        self.script: list[Exception | str] = []
        self.reconnects = 0
        self.calls = 0

    def connect(self) -> None:  # নেটওয়ার্ক নয় — শুধু অবস্থা-চিহ্ন
        self._initialized = True

    def _reconnect(self) -> None:  # বাস্তব HTTP নয় — গণনাই যথেষ্ট
        self.reconnects += 1
        self._initialized = True

    def _send_request(self, method: str, params: dict) -> object:
        self.calls += 1
        step = self.script.pop(0) if self.script else "ok"
        if isinstance(step, Exception):
            raise step
        return {"result": step, "calls": self.calls}


def _rpc_session_dead() -> mtc.McpTowerError:
    # বাংলা: Tower-এর আসল recovery contract এর হুবহু রূপ (HTTP 200 + JSON-RPC error)
    return mtc.McpTowerError(
        'RPC error -32001: Session not found. Send a new initialize request to establish a session.'
    )


class SessionReinitContract(unittest.TestCase):
    def test_rpc_32001_triggers_single_reinit_and_retry(self):
        c = _ClientHarness()
        c.script = [_rpc_session_dead(), "ok"]
        res = c.call_tool("status", {})
        self.assertEqual(c.reconnects, 1, "একবারই auto-reinit হবে")
        self.assertEqual(c.calls, 2, "মূল + এক পুনঃপ্রচেষ্টা")
        self.assertEqual(res["result"], "ok")

    def test_http_404_also_treated_as_session_lost(self):
        c = _ClientHarness()
        c.script = [mtc.McpTowerConnectionError("HTTP 404"), "ok"]
        res = c.call_tool("status", {})
        self.assertEqual(c.reconnects, 1)
        self.assertEqual(res["result"], "ok")

    def test_other_errors_are_not_retried(self):
        c = _ClientHarness()
        c.script = [mtc.McpTowerRateLimitedError("HTTP 429")]
        with self.assertRaises(mtc.McpTowerError):
            c.call_tool("status", {})
        self.assertEqual(c.reconnects, 0, "429 = rate-limited — reconnect নয়")
        self.assertEqual(c.calls, 1)

    def test_failed_retry_raises_original_error(self):
        c = _ClientHarness()
        dead = _rpc_session_dead()
        c.script = [dead, _rpc_session_dead()]  # পুনঃপ্রচেষ্টাও মৃত
        with self.assertRaises(mtc.McpTowerError):
            c.call_tool("status", {})
        self.assertEqual(c.reconnects, 1)

    def test_no_retry_spam(self):
        # বাংলা: টানা ৩ বার সেশন-মৃত্যু এলেও মোট পুনঃপ্রচেষ্টা ১ — Rule 18
        c = _ClientHarness()
        c.script = [_rpc_session_dead(), _rpc_session_dead(), _rpc_session_dead()]
        with self.assertRaises(mtc.McpTowerError):
            c.call_tool("status", {})
        self.assertEqual(c.calls, 2)
        self.assertEqual(c.reconnects, 1)

    def test_helper_classification(self):
        self.assertTrue(mtc._session_lost(_rpc_session_dead()))
        self.assertTrue(mtc._session_lost(mtc.McpTowerConnectionError("HTTP 404")))
        self.assertFalse(mtc._session_lost(mtc.McpTowerRateLimitedError("HTTP 429")))
        self.assertFalse(mtc._session_lost(mtc.McpTowerTimeoutError("Timeout: x")))
        self.assertFalse(mtc._session_lost(ValueError("unrelated")))


if __name__ == "__main__":
    unittest.main()
