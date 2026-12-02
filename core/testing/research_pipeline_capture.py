"""core/testing/research_pipeline_capture.py — shared offline capture of the
deep-research pipeline prompts (anti-duplication single home).

বাংলা: curriculum/recall-এর wiring যাচাইয়ে একই fake-LLM pipeline-চালনা একাধিক
টেস্টে ছিল — CI dup-guard ঠিকভাবেই ধরেছিল; এখন একমাত্র বাসা এখানে।
"""
from __future__ import annotations

import asyncio
import contextlib
import json
from typing import Any
from unittest.mock import patch


def capture_pipeline_prompts(
    module: Any,
    *,
    query: str,
    recalled_knowledge: bool = False,
    knowledge_insights: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Run the research pipeline offline and return every captured prompt.

    ``module`` = imported ``api.routes.deep_research``. When
    ``recalled_knowledge`` is true, ``recall_insights`` is replaced with a
    fake returning ``knowledge_insights`` (default: one honesty record).
    """
    captured: list[str] = []

    async def _fake_llm(prompt: str, user_id: str, task_type: str = "deep_research") -> str:
        captured.append(prompt)
        if task_type == "deep_research_sub_queries":
            return '["q1"]'
        if task_type == "deep_research_synthesis":
            return "synth"
        return json.dumps(
            {
                "title": "t",
                "summary": "s",
                "sections": [],
                "sources": [{"title": "T", "url": "https://e.x", "snippet": "s"}],
            }
        )

    async def _fake_search(query: str, user_id: str) -> list[dict[str, Any]]:
        return [{"title": "T", "url": "https://e.x", "snippet": "s"}]

    async def _noop(*args: Any, **kwargs: Any) -> None:
        return None

    async def _fake_recall(query: str, *, limit: int = 3) -> list[dict[str, Any]]:
        return list(knowledge_insights or [])

    patches = [
        patch.object(module, "_llm_call", _fake_llm),
        patch.object(module, "_web_search", _fake_search),
        patch.object(module, "_index_findings", _noop),
        patch.object(module, "_save_session", _noop),
    ]
    if recalled_knowledge:
        patches.append(patch.object(module, "recall_insights", _fake_recall))
    with contextlib.ExitStack() as stack:
        for item in patches:
            stack.enter_context(item)
        asyncio.run(
            module._run_research_pipeline(query=query, user_id="usr_test", max_steps=9)
        )
    return captured
