"""Slice 1 adapter tests: File/Redis spill stores + LLM summarizer (real repo)।"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock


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
