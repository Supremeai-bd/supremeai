"""Real-repo-ready যাচাই: canonical import, alias identity, feature flag,
production adapter (file/redis spill, SSOT policy, sqlite session, env vault,
sandbox providers), SQLAlchemy model আকৃতি।

এই test গুলো আসল repo-র tests/ ফোল্ডারে বসানোর জন্য লেখা —
import সব core.* canonical path-এ, কোনো sys.path হ্যাক নেই।
"""
import importlib
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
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


class TestSpillStores(unittest.TestCase):
    def test_file_store_roundtrip(self):
        from core.knowledge.context_compaction import ToolOutputSpiller
        from core.knowledge.spill_stores import FileSpillStorage

        with tempfile.TemporaryDirectory() as td:
            spiller = ToolOutputSpiller(FileSpillStorage(Path(td) / "spill"), max_inline_tokens=50)
            big = "বিষয়বস্তু " * 2000
            r = spiller.spill_if_needed(big, tool_name="browser_read")
            self.assertTrue(r.spilled)
            self.assertEqual(spiller.retrieve(r.locator), big)

    def test_redis_store_with_fake_transport(self):
        from core.knowledge.spill_stores import RedisRestSpillStorage

        sent: dict[str, str] = {}
        calls = []

        def fake_transport(url, headers, body):
            calls.append((url, headers, body))
            import json as _json
            cmd = _json.loads(body)
            if cmd[0] == "SET":
                sent[cmd[1]] = cmd[2]
                return '{"result":"OK"}'
            return _json.dumps({"result": sent.get(cmd[1])})

        with mock.patch.dict(os.environ, {"UPSTASH_REDIS_REST_URL": "https://redis.example.com",
                                          "UPSTASH_REDIS_REST_TOKEN": "test-token"}):
            store = RedisRestSpillStorage(transport=fake_transport)
            store.put("spill://t/1", "হ্যালো")
            self.assertEqual(store.get("spill://t/1"), "হ্যালো")
        self.assertIn("Authorization", calls[0][1])
        self.assertEqual(calls[0][1]["Authorization"], "Bearer test-token")

    def test_redis_store_missing_env_ref_raises(self):
        from core.knowledge.spill_stores import RedisRestSpillStorage

        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                RedisRestSpillStorage(transport=lambda u, h, b: "{}").put("k", "v")


class TestLLMSummarizer(unittest.TestCase):
    def test_llm_summary_used_and_truncated(self):
        from core.knowledge.compaction_summarizer import LLMBackedSummarizer
        from core.knowledge.context_compaction import Message

        s = LLMBackedSummarizer(lambda prompt: "সংক্ষিপ্ত ফলাফল " * 400, max_summary_tokens=20)
        out = s([Message("user", "কিছু কথা")])
        from core.knowledge.context_compaction import estimate_tokens
        self.assertLessEqual(estimate_tokens(out), 21)

    def test_llm_failure_falls_back_to_extractive(self):
        from core.knowledge.compaction_summarizer import LLMBackedSummarizer
        from core.knowledge.context_compaction import Message

        def boom(prompt):
            raise RuntimeError("LLM down")

        out = LLMBackedSummarizer(boom)([Message("user", "গুরুত্বপূর্ণ প্রথম লাইন")])
        self.assertIn("গুরুত্বপূর্ণ প্রথম লাইন", out)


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


class TestSQLiteSessionStore(unittest.TestCase):
    def test_sqlite_roundtrip_and_resume(self):
        from core.policy.capability_seam import SandboxTier  # noqa: F401 (import sanity)
        from core.session_events.event_log import AppendOnlySessionLog
        from core.session_events.sqlite_store import SQLiteEventStore

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "events.db"
            log1 = AppendOnlySessionLog(SQLiteEventStore(db))
            log1.append("s9", "turn/start")
            log1.append("s9", "todo/upsert", {"id": "t1", "text": "sqlite-এ টেকে"})
            log2 = AppendOnlySessionLog(SQLiteEventStore(db))  # নতুন connection = restart-এর রূপক
            proj = log2.replay("s9")
            self.assertEqual(proj.todos, {"t1": "sqlite-এ টেকে"})
            ev = log2.append("s9", "turn/end", {"status": "success"})
            self.assertEqual(ev.seq, 3)

    def test_duplicate_seq_rejected_by_db(self):
        from core.session_events.event_log import SessionEvent
        from core.session_events.sqlite_store import SQLiteEventStore

        store = SQLiteEventStore(":memory:")
        ev = SessionEvent(seq=1, session_id="s", type="turn/start", payload={}, ts=1.0)
        store.append(ev)
        with self.assertRaises(sqlite3.IntegrityError):
            store.append(ev)  # PRIMARY KEY (session_id, seq) আটকায়


class TestEnvVaultAndSandboxProviders(unittest.TestCase):
    def test_env_vault_resolve_and_describe_no_secret(self):
        from core.security.env_vault import EnvVaultAdapter

        vault = EnvVaultAdapter({"OPENAI": "sk-env-secret-999"})
        self.assertEqual(vault.resolve("openai"), "sk-env-secret-999")
        self.assertNotIn("sk-env-secret", str(vault.describe("openai").to_public_dict()))

    def test_bwrap_unavailable_raises_loudly(self):
        from core.policy.capability_seam import SandboxTier
        from core.sandbox.providers import BwrapProvider, SandboxEnforcementUnavailable

        with mock.patch("core.sandbox.providers.shutil.which", return_value=None):
            with self.assertRaises(SandboxEnforcementUnavailable):
                BwrapProvider("/tmp").run(["ls"], SandboxTier.READ_ONLY, "/tmp")

    def test_bwrap_available_builds_unshare_argv(self):
        from core.policy.capability_seam import SandboxTier
        from core.sandbox.providers import BwrapProvider

        fake_completed = mock.Mock(returncode=0, stdout="hi", stderr="")
        with tempfile.TemporaryDirectory() as td, \
                mock.patch("core.sandbox.providers.shutil.which", return_value="/usr/bin/bwrap"), \
                mock.patch("core.sandbox.providers.subprocess.run", return_value=fake_completed) as run_mock:
            BwrapProvider(td).run(["ls", "."], SandboxTier.READ_ONLY, td)
            argv = run_mock.call_args[0][0]
            self.assertEqual(argv[0], "bwrap")
            self.assertIn("--unshare-all", argv)
            self.assertIn(td, argv)


class TestSQLAlchemyModelShape(unittest.TestCase):
    def test_model_tablename_and_columns(self):
        from core.models.agent_session_event import AgentSessionEvent

        self.assertEqual(AgentSessionEvent.__tablename__, "agent_session_events")
        cols = [c for c in vars(AgentSessionEvent) if not c.startswith("_")]
        for expected in ("id", "session_id", "seq", "type", "payload", "parent_turn_id", "created_at"):
            self.assertIn(expected, cols)


if __name__ == "__main__":
    unittest.main()
