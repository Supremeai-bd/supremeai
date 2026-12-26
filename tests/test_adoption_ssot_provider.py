"""Slice 4 tests: SSOT-backed policy provider, fail-closed (real repo)।"""
import unittest


class TestSSOTProvider(unittest.TestCase):
    def _def(self, **kw):
        from core.policy.capability_seam import CapabilityDefinition
        return CapabilityDefinition(name="x_tool", **kw)

    def test_ssot_deny_wins(self):
        from core.policy.ssot_provider import SSOTPolicyProvider

        p = SSOTPolicyProvider(lambda key: {"effect": "deny"})
        d = p.decide(self._def(), frozenset({"*"}))
        self.assertFalse(d.allowed)

    def test_ssot_unavailable_fail_closed(self):
        from core.policy.ssot_provider import SSOTPolicyProvider

        def broken(key):
            raise ConnectionError("SSOT down")

        p = SSOTPolicyProvider(broken)
        d = p.decide(self._def(required_scope="s:read"), frozenset({"s:read"}))
        self.assertFalse(d.allowed)
        self.assertIn("fail-closed", d.reason)

    def test_no_dynamic_rule_uses_baseline(self):
        from core.policy.ssot_provider import SSOTPolicyProvider

        p = SSOTPolicyProvider(lambda key: None)
        self.assertTrue(p.decide(self._def(required_scope="s:read"), frozenset({"s:read"})).allowed)
        self.assertFalse(p.decide(self._def(required_scope="s:read"), frozenset()).allowed)
