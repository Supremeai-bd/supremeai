"""Real-repo-ready যাচাই: canonical import, alias identity, feature flag,
এবং SQLAlchemy model আকৃতি।

(Adapter-specific test গুলো নিজ নিজ ফাইল test_adoption_context_adapters.py,
test_adoption_ssot_provider.py, test_adoption_session_sqlite.py, ও
test_adoption_sandbox_providers.py-তে রয়েছে — এখানে ডুপ্লিকেট রাখা হয়নি।)
"""
import importlib
import os
import unittest
from typing import ClassVar
from unittest import mock


class TestCanonicalImports(unittest.TestCase):
    MODULES: ClassVar[list[str]] = [
        "core.knowledge.context_compaction",
        "core.knowledge.spill_stores",
        "core.knowledge.compaction_summarizer",
        "core.knowledge.workspace_context",
        "core.agents.runtime.loop_guard",
        "core.agents.runtime.hooks",
        "core.agents.skill_catalog",
        "core.policy.capability_seam",
        "core.policy.ssot_provider",
        "core.policy.profiles",
        "core.security.write_only_vault",
        "core.security.env_vault",
        "core.session_events.event_log",
        "core.session_events.sqlite_store",
        "core.llm.llm_gateway.retry_failover",
        "core.skills.recipes",
        "core.orchestration.subagent_tree",
        "core.orchestration.plan_act",
        "core.jobs.runtime",
        "core.observability.telemetry_redaction",
        "core.storage.schema_catalog",
        "core.storage.attachments",
        "core.sandbox.runner",
        "core.sandbox.providers",
        "core.evaluation.repo_map",
        "core.evaluation.gap_baseline",
        "core.evaluation.ts_repo_map",
        "core.evaluation.session_corpus",
        "core.models.agent_session_event",
    ]

    def test_every_canonical_module_imports(self):
        for name in self.MODULES:
            with self.subTest(module=name):
                mod = importlib.import_module(name)
                self.assertIsNotNone(mod)

    def test_flat_alias_is_same_object_as_canonical(self):
        alias = importlib.import_module("core.context_compaction")
        canonical = importlib.import_module("core.knowledge.context_compaction")
        self.assertIs(alias, canonical)

    def test_feature_flags_exist_and_default_off(self):
        for name in self.MODULES:
            mod = importlib.import_module(name)
            flag = getattr(mod, "FEATURE_FLAG", None)
            if flag is None:
                continue
            with self.subTest(flag=flag):
                self.assertTrue(flag.startswith("SUPREMEAI_"))
                with mock.patch.dict(os.environ, {}, clear=True):
                    self.assertFalse(mod._feature_enabled())
                with mock.patch.dict(os.environ, {flag: "true"}):
                    self.assertTrue(mod._feature_enabled())


class TestSQLAlchemyModelShape(unittest.TestCase):
    def test_model_tablename_and_columns(self):
        from core.models.agent_session_event import AgentSessionEvent

        self.assertEqual(AgentSessionEvent.__tablename__, "agent_session_events")
        cols = [c for c in vars(AgentSessionEvent) if not c.startswith("_")]
        for expected in ("id", "session_id", "seq", "type", "payload", "parent_turn_id", "created_at"):
            self.assertIn(expected, cols)


if __name__ == "__main__":
    unittest.main()
