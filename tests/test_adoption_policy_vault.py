"""Policy seam / sandbox / one-time token / plan gate / hot-reload + credential seam-এর test।"""
import unittest

from core.policy.capability_seam import (
    CapabilityDefinition,
    CapabilitySeam,
    OneTimeApprovalToken,
    PlanApprovalGate,
    RoutingConfig,
    RoutingConfigStore,
    SandboxTier,
    StaticPolicyProvider,
)
from core.security.write_only_vault import CredentialStore, load_workspace_env


def build_seam():
    seam = CapabilitySeam(StaticPolicyProvider(deny={"danger_tool"}))
    seam.register(CapabilityDefinition(name="health_read", required_scope="health:read", risk_level="R0"))
    seam.register(CapabilityDefinition(name="db_write", required_scope="db:write", risk_level="R2",
                                        sandbox_tier=SandboxTier.WORKSPACE_WRITE))
    seam.register(CapabilityDefinition(name="admin_op", admin_only=True, risk_level="R3"))
    seam.register(CapabilityDefinition(name="danger_tool", risk_level="R0"))
    seam.register(CapabilityDefinition(name="shell_run", sandbox_tier=SandboxTier.DANGER_FULL_ACCESS, risk_level="R1"))
    return seam


class TestPolicySeam(unittest.TestCase):
    def test_preview_allowed_and_denied(self):
        seam = build_seam()
        p1 = seam.preview("health_read", frozenset({"health:read"}))
        self.assertTrue(p1.allowed)
        self.assertTrue(p1.preview_only)
        p2 = seam.preview("health_read", frozenset())
        self.assertFalse(p2.allowed)
        self.assertIn("Scope", p2.reason)
        p3 = seam.preview("danger_tool", frozenset({"*"}))
        self.assertFalse(p3.allowed)  # dynamic deny preview-তেও দেখা যায়

    def test_admin_only_requires_admin_scope(self):
        seam = build_seam()
        d = seam.authorize("admin_op", subject="agent-1", subject_scopes=frozenset({"health:read"}))
        self.assertFalse(d.allowed)
        self.assertIn("Admin scope", d.reason)

    def test_risky_needs_one_time_token_and_token_single_use(self):
        seam = build_seam()
        scopes = frozenset({"db:write"})
        # token ছাড়া হবে না
        d = seam.authorize("db_write", subject="agent-1", subject_scopes=scopes,
                           granted_tier=SandboxTier.WORKSPACE_WRITE)
        self.assertFalse(d.allowed)
        self.assertTrue(d.requires_one_time_approval)
        # token দিয়ে হবে, দ্বিতীয়বার একই token দিয়ে হবে না
        tok = seam.tokens.issue("db_write", subject="agent-1")
        d2 = seam.authorize("db_write", subject="agent-1", subject_scopes=scopes,
                            granted_tier=SandboxTier.WORKSPACE_WRITE, approval_token=tok)
        self.assertTrue(d2.allowed)
        d3 = seam.authorize("db_write", subject="agent-1", subject_scopes=scopes,
                            granted_tier=SandboxTier.WORKSPACE_WRITE, approval_token=tok)
        self.assertFalse(d3.allowed)

    def test_token_wrong_subject_fails_but_not_consumed(self):
        tok_svc = OneTimeApprovalToken()
        tok = tok_svc.issue("cap", subject="alice")
        self.assertFalse(tok_svc.redeem(tok, "cap", subject="bob"))
        self.assertTrue(tok_svc.redeem(tok, "cap", subject="alice"))
        self.assertFalse(tok_svc.redeem(tok, "cap", subject="alice"))  # reuse নেই

    def test_sandbox_tier_escalation_needs_approval(self):
        seam = build_seam()
        d = seam.authorize("shell_run", subject="agent-1", subject_scopes=frozenset(),
                           granted_tier=SandboxTier.READ_ONLY)
        self.assertFalse(d.allowed)
        self.assertTrue(d.requires_one_time_approval)
        tok = seam.tokens.issue("shell_run", subject="agent-1")
        d2 = seam.authorize("shell_run", subject="agent-1", subject_scopes=frozenset(),
                            granted_tier=SandboxTier.READ_ONLY, approval_token=tok)
        self.assertTrue(d2.allowed)

    def test_simple_readonly_capability_no_token_needed(self):
        seam = build_seam()
        d = seam.authorize("health_read", subject="v", subject_scopes=frozenset({"health:read"}))
        self.assertTrue(d.allowed)


class TestPlanGate(unittest.TestCase):
    def test_execute_only_after_approve(self):
        gate = PlanApprovalGate()
        gate.propose("p1", "৩টা ফাইল বদলাব", "db_write")
        with self.assertRaises(PermissionError):
            gate.mark_executed("p1")  # approve ছাড়া execute নয়
        gate.approve("p1")
        self.assertEqual(gate.mark_executed("p1").state, "executed")

    def test_rejected_plan_cannot_execute_or_reapprove(self):
        gate = PlanApprovalGate()
        gate.propose("p2", "কিছু একটা", "x")
        gate.reject("p2")
        with self.assertRaises(ValueError):
            gate.approve("p2")
        with self.assertRaises(PermissionError):
            gate.mark_executed("p2")


class TestHotReload(unittest.TestCase):
    def test_next_request_sees_new_config_without_restart(self):
        store = RoutingConfigStore(RoutingConfig(version=1, task_model_map={"chat": "model-a"}))
        self.assertEqual(store.for_request("chat").task_model_map["chat"], "model-a")
        store.update({"chat": "model-b"})
        cfg = store.for_request("chat")  # একই object, নতুন config — restart ছাড়াই
        self.assertEqual(cfg.version, 2)
        self.assertEqual(cfg.task_model_map["chat"], "model-b")


class TestCredentialSeam(unittest.TestCase):
    def test_save_returns_masked_descriptor_without_secret(self):
        store = CredentialStore()
        desc = store.save("openai", "sk-super-secret-value-1234")
        pub = desc.to_public_dict()
        self.assertNotIn("sk-super-secret", str(pub))
        self.assertNotIn("sk-super-secret", repr(desc))
        self.assertIn("writeOnly", pub)

    def test_resolve_from_env_ref_first_then_vault(self):
        store = CredentialStore()
        store.save("groq", "vault-secret")
        self.assertEqual(store.resolve_for_request("groq", environ={"GROQ": "env-secret"}), "env-secret")
        self.assertEqual(store.resolve_for_request("groq", environ={}), "vault-secret")
        with self.assertRaises(KeyError):
            store.resolve_for_request("missing", environ={})

    def test_workspace_env_blocks_process_control_vars(self):
        # ENV/LD_PRELOAD/PYTHONPATH/PATH blocked: launch env-ই শুধু সেট করবে
        content = (
            "APP_NAME=supremeai\nENV=production\nLD_PRELOAD=/evil.so\n"
            "PYTHONPATH=/evil\nPATH=/evil/bin\nMY_FLAG=1"
        )
        allowed, blocked = load_workspace_env(content)
        self.assertEqual(allowed, {"APP_NAME": "supremeai", "MY_FLAG": "1"})
        for k in ("ENV", "LD_PRELOAD", "PYTHONPATH", "PATH"):
            self.assertIn(k, blocked)

    def test_env_allowlist_mode(self):
        allowed, blocked = load_workspace_env("A=1\nB=2\nC=3", allowlist={"A", "C"})
        self.assertEqual(allowed, {"A": "1", "C": "3"})
        self.assertIn("B", blocked)


if __name__ == "__main__":
    unittest.main()
