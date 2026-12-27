#!/usr/bin/env python3
"""Offline tests for the #1729 gateway root lockdown.

Two layers:
  1. Pure-function contract tests on service/status_publication.py (importable
     without fastapi).
  2. AST-level regression pins on gateway/service/app.py and
     gateway/service/auth_verification.py (the auth-verification cluster was
     extracted there on 2026-11-24; handlers merge across both files).
     Pins survive without importing the app.

Run:  python -m unittest tests.test_status_publication -v
(or: python tests/test_status_publication.py)
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "apps" / "gateway" / "service"))

import status_publication as sp

APP_PATH = REPO_ROOT / "apps" / "gateway" / "service" / "app.py"
# Auth-verification cluster was extracted to .auth_verification (2026-11-24);
# the AST pins deliberately follow the gate wherever it lives.
AUTH_PATH = REPO_ROOT / "apps" / "gateway" / "service" / "auth_verification.py"


class _SourceBundle:
    """Parse both gateway source files and expose a merged handler map."""

    @classmethod
    def handlers(cls):
        merged = {}
        for path in (APP_PATH, AUTH_PATH):
            if not path.exists():
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    merged.setdefault(node.name, node)
        return merged


class PayloadContract(unittest.TestCase):
    def test_public_root_is_exactly_four_fields(self):
        p = sp.build_public_root_payload(chat_ready=True)
        self.assertEqual(tuple(sorted(p)), tuple(sorted(sp.PUBLIC_ROOT_FIELDS)))
        self.assertEqual(p["status"], "healthy")
        self.assertTrue(p["chat_ready"])

    # বাংলা মন্তব্য (#1044): ভার্সন SSOT — হার্ডকোড-ড্রিফট র্যাচেট।
    def test_version_ssot_matches_repo_version_file(self):
        # হাব-পরীক্ষা: resolve_version() রিপো-রুটের VERSION ফাইলের মান ফেরত দেয়
        version_file = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertEqual(sp.resolve_version(), version_file)
        root_payload = sp.build_public_root_payload(chat_ready=True)
        self.assertEqual(root_payload["version"], version_file)

    def test_version_fallback_when_file_missing(self):
        # বাংলা: VERSION অনুপস্থিত/অপাঠ্য হলে fail-soft fallback — probe পথ কখনো ভাঙে না
        # পদ্ধতি: মডিউল-লেভেল __file__ বানানো পাথে বদলে দিয়ে OSError-পথ প্রমাণ (Path subclass নয়)।
        # Q2 (2026-12-28): fallback-এর মান এখন sync_versions গেটের surface — টেস্ট SSOT-আইন
        # মেনে চলে (fallback == root VERSION), হার্ডকোড "2.0.0" আর দ্বিতীয় সত্য-উৎস হবে না।
        original_file = sp.__file__
        try:
            sp.__file__ = "/nonexistent/repo-root-for-1044-test/gateway/service/status_publication.py"
            self.assertEqual(sp.resolve_version(), sp._FALLBACK_VERSION)
            version_file = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
            self.assertEqual(sp._FALLBACK_VERSION, version_file)
        finally:
            sp.__file__ = original_file

    def test_app_py_has_no_hardcoded_version_literals(self):
        # বাংলা: app.py-তে version="2.0.0" রকমের হার্ডকোড আর ফিরে আসতে পারবে না (র্যাচেট)
        source = APP_PATH.read_text(encoding="utf-8")
        self.assertNotIn('version="2.0.0"', source)
        self.assertGreaterEqual(source.count("resolve_version()"), 2)

    def test_liveness_has_no_fleet_detail(self):
        p = sp.build_liveness_payload(
            status="healthy",
            service_name="supremeai-api",
            version="2.0.0",
            chat_ready=True,
            timestamp="2026-10-28T00:00:00+00:00",
        )
        self.assertEqual(tuple(sorted(p)), tuple(sorted(sp.LIVENESS_FIELDS)))
        self.assertEqual(p["status"], "healthy")
        self.assertEqual(p["timestamp"], "2026-10-28T00:00:00+00:00")

    def test_no_operator_fields_in_public_payloads(self):
        for payload in (
            sp.build_public_root_payload(),
            sp.build_liveness_payload("healthy", "s", "v", False, "t"),
        ):
            self.assertEqual(sp.assert_no_operator_fields(payload), payload)

    def test_guard_raises_on_any_operator_field(self):
        for field in sp.OPERATOR_ONLY_FIELDS:
            with self.assertRaises(ValueError):
                sp.assert_no_operator_fields({"status": "healthy", field: "x"})

    def test_operator_only_fields_cover_audit_findings(self):
        # The eight sensitive field families the #1729 auditor observed live.
        for field in (
            "total_keys",
            "total_healthy_keys",
            "stealth_priority1_configured",
            "stealth_dns",
            "web_session_status",
            "webhook_scout",
            "telegram_webhook_configured",
            "active_providers",
            "web_transport",
        ):
            self.assertIn(field, sp.OPERATOR_ONLY_FIELDS)

    def test_liveness_timestamp_is_passthrough(self):
        p = sp.build_liveness_payload("healthy", "s", "v", True, "ts-123")
        self.assertEqual(p["timestamp"], "ts-123")

    def test_readiness_ready_is_exactly_three_fields(self):
        p = sp.build_readiness_payload("ready", True, "ts-123")
        self.assertEqual(tuple(sorted(p)), ("chat_ready", "status", "timestamp"))
        self.assertTrue(p["chat_ready"])

    def test_readiness_degraded_adds_generic_reason_only(self):
        p = sp.build_readiness_payload("degraded", False, "ts-123", reason="generic")
        self.assertEqual(tuple(sorted(p)), ("chat_ready", "reason", "status", "timestamp"))
        self.assertEqual(p["reason"], "generic")

    def test_readiness_rejects_operator_fields(self):
        for field in ("stealth_dns", "stealth_priority1_configured"):
            with self.assertRaises(ValueError):
                sp.assert_no_operator_fields({"status": "ready", field: "x"})


class AppRegressionPins(unittest.TestCase):
    """AST-level pins on app.py (no fastapi import needed)."""

    @classmethod
    def setUpClass(cls):
        cls.handlers = _SourceBundle.handlers()

    def _route_decorators(self, fn):
        routes = []
        for dec in fn.decorator_list:
            if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                if dec.func.attr in ("get", "api_route") and dec.args:
                    routes.append(ast.literal_eval(dec.args[0]))
                elif dec.func.attr in ("get", "api_route"):
                    routes.append(dec.func.attr)
        return routes

    def test_public_root_exists_and_is_minimal(self):
        fn = self.handlers.get("public_root")
        self.assertIsNotNone(fn, "public_root handler missing")
        body_src = ast.unparse(fn)
        for field in sp.OPERATOR_ONLY_FIELDS:
            self.assertNotIn(field, body_src, f"operator field {field} in public_root")
        self.assertIn("build_public_root_payload", body_src)
        self.assertIn("assert_no_operator_fields", body_src)

    def test_root_route_no_longer_shares_liveness_handler(self):
        fn = self.handlers.get("public_root")
        routes = self._route_decorators(fn)
        self.assertEqual(routes, ["/"], f"public_root must serve only '/', got {routes}")

    def test_health_check_is_redacted(self):
        fn = self.handlers.get("health_check")
        self.assertIsNotNone(fn)
        body_src = ast.unparse(fn)
        for field in sp.OPERATOR_ONLY_FIELDS:
            self.assertNotIn(field, body_src, f"operator field {field} in health_check")
        self.assertIn("build_liveness_payload", body_src)

    def _payload_keys(self, fn):
        """String keys the handler can ship: dict-literal keys + call kwargs.

        #1902 lesson: a substring scan over the handler body cannot distinguish
        'mentions stealth state' (legitimate — /readyz must consult the DNS
        snapshot for its 503 capability decision) from 'ships the field'.
        Structural key extraction pins what the payload can contain.
        """
        keys = set()
        for node in ast.walk(fn):
            if isinstance(node, ast.Dict):
                for k in node.keys:
                    if isinstance(k, ast.Constant) and isinstance(k.value, str):
                        keys.add(k.value)
            elif isinstance(node, ast.keyword) and node.arg:
                keys.add(node.arg)
        return keys

    def test_readiness_check_is_redacted(self):
        # #1902: the capability probe was the last public surface shipping the
        # stealth posture block. The handler still CONSULTS _stealth_dns_snapshot
        # for its 503 capability decision (that is the probe's job); the pin is
        # structural — no operator-only field may appear as a payload key.
        fn = self.handlers.get("readiness_check")
        self.assertIsNotNone(fn, "readiness_check handler missing")
        body_src = ast.unparse(fn)
        self.assertIn("build_readiness_payload", body_src)
        leaked = self._payload_keys(fn) & set(sp.OPERATOR_ONLY_FIELDS)
        self.assertEqual(leaked, set(), f"operator fields shipped by readiness_check: {leaked}")

    def test_readyz_route_preserved(self):
        routes = self._route_decorators(self.handlers["readiness_check"])
        self.assertIn("/readyz", routes, f"readyz route lost, got {routes}")

    def test_liveness_routes_preserved(self):
        routes = self._route_decorators(self.handlers["health_check"])
        for r in ("/health", "/healthz", "/api/health", "/api/v1/health", "/v1/health"):
            self.assertIn(r, routes, f"liveness route {r} lost")

    def test_internal_status_exists_behind_strict_gate(self):
        fn = self.handlers.get("internal_status")
        self.assertIsNotNone(fn, "internal_status handler missing")
        body_src = ast.unparse(fn)
        self.assertIn("_require_operator_key", body_src)
        self.assertIn("total_keys", body_src)  # full fleet detail lives here now

    def test_scout_status_is_gated(self):
        fn = self.handlers.get("webhook_scout_status")
        self.assertIsNotNone(fn)
        self.assertIn("_require_operator_key", ast.unparse(fn))

    def test_strict_gate_has_no_guest_passthrough(self):
        fn = self.handlers.get("_require_operator_key")
        self.assertIsNotNone(fn, "_require_operator_key missing")
        # Call-level check (docstring may legitimately explain why guest trust is banned):
        calls = {
            ast.unparse(n.func) for n in ast.walk(fn) if isinstance(n, ast.Call)
        }
        # Neither legacy nor current guest helper may grant operator access.
        self.assertNotIn("_is_guest_request", calls, "operator gate must not call guest pass-through")
        self.assertNotIn("_is_verified_guest", calls, "operator gate must not call guest pass-through")
        body_src = ast.unparse(fn)
        # The operator gate is deliberately NOT backed by verify_key / client API
        # keys (see its docstring): it must exact-match the dedicated OPERATOR_KEYS
        # credential set so client keys can never read fleet telemetry.
        self.assertIn("OPERATOR_KEYS", body_src)

    def test_guest_mode_still_serves_chat(self):
        # The guest pass-through must remain for the chat surface (scope discipline):
        # _verify_client_auth keeps a server-issued signed-guest branch
        # (_is_verified_guest; historically _is_guest_request).
        fn = self.handlers.get("_verify_client_auth")
        self.assertIsNotNone(fn)
        body_src = ast.unparse(fn)
        self.assertTrue(
            "_is_verified_guest" in body_src or "_is_guest_request" in body_src,
            "_verify_client_auth lost its signed-guest branch",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
