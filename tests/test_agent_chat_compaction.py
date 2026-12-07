"""PLAN-002 compaction wiring — AgentChatLoop history token-budget compaction.

Pins:
* ``plan_history_compaction`` (pure): oldest-first pair eviction, system
  messages pinned, ``keep_last`` protection, budget respected when possible;
* loop integration: over-budget history is compacted into a labeled summary
  block before synthesis (evicted markers gone, recent tail kept);
* summarizer failure degrades honestly (labeled fallback block, synthesis
  still answers — never a fabricated summary);
* under-budget turns are a strict no-op (single gateway call, no block).

Everything offline: the LLM gateway is an injected recording fake.
"""

from __future__ import annotations

import pytest

from core.agent_chat_loop import HISTORY_TOKEN_BUDGET, AgentChatLoop
from core.prompt_handler import (
    COMPACTION_BLOCK_LABEL,
    estimate_messages_tokens,
    plan_history_compaction,
)


@pytest.fixture(autouse=True)
def _hermetic_memory_store(tmp_path, monkeypatch):
    """Same hermetic guard as test_agent_chat_loop.py (passive memory absorb)."""
    monkeypatch.setenv("SUPREMEAI_MEMORY_GRAPH_DIR", str(tmp_path / "memory_graph"))
    yield


def _msg(role: str, chars: int = 40) -> dict:
    return {"role": role, "content": "x" * chars}


# ── pure helper ──────────────────────────────────────────────────────────────


def test_plan_under_budget_evicts_nothing():
    messages = [_msg("user"), _msg("assistant"), _msg("user")]
    kept, evicted = plan_history_compaction(messages, token_budget=10_000)
    assert kept == messages
    assert evicted == []


def test_plan_evicts_oldest_pairs_until_budget_met():
    # 20 messages x 10 tokens = 200 tokens; budget 100 -> evict 5 pairs.
    messages = [_msg("user" if i % 2 == 0 else "assistant") for i in range(20)]
    kept, evicted = plan_history_compaction(messages, token_budget=100, keep_last=4)
    assert [m["role"] for m in evicted] == ["user", "assistant"] * 5
    assert kept[0] is messages[10]
    assert estimate_messages_tokens(kept) <= 100


def test_plan_never_evicts_system_messages():
    messages = [
        _msg("system"),
        _msg("user"),
        _msg("assistant"),
        _msg("user"),
        _msg("assistant"),
        _msg("user"),
        _msg("assistant"),
    ]
    kept, evicted = plan_history_compaction(messages, token_budget=30, keep_last=2)
    assert [m["role"] for m in kept] == ["system", "user", "assistant"]
    assert kept[0] is messages[0]
    assert [m["role"] for m in evicted] == ["user", "assistant", "user", "assistant"]


def test_plan_keep_last_protection_wins_over_budget():
    messages = [_msg("user" if i % 2 == 0 else "assistant") for i in range(6)]
    kept, evicted = plan_history_compaction(messages, token_budget=1, keep_last=4)
    assert len(evicted) == 2
    assert len(kept) == 4
    assert kept[0] is messages[2]


def test_plan_single_evict_when_front_is_assistant():
    roles = ["assistant", "user", "assistant", "user", "assistant"]
    messages = [_msg(r) for r in roles]
    kept, evicted = plan_history_compaction(messages, token_budget=20, keep_last=2)
    assert [m["role"] for m in evicted] == ["assistant", "user", "assistant"]
    assert [m["role"] for m in kept] == ["user", "assistant"]


# ── loop integration ─────────────────────────────────────────────────────────


class RecordingLLM:
    """Fake LLMGateway: compaction calls return a canned summary; synthesis streams."""

    def __init__(self, *, summary="SUMMARY: prior decisions preserved", fail_summary=False):
        self.summary = summary
        self.fail_summary = fail_summary
        self.calls: list[dict] = []

    async def acompletion(self, prompt=None, context=None, stream=False, model=None, **kwargs):
        self.calls.append(
            {"prompt": prompt, "stream": stream, "context": context, "model": model}
        )
        if prompt and "memory compressor" in prompt:
            if self.fail_summary:
                raise RuntimeError("summarizer down")
            return {"success": True, "text": self.summary, "model": "fake"}
        if stream:

            async def _gen():
                yield "final "
                yield "answer"

            return _gen()
        return {"success": True, "text": "final answer", "model": "fake"}


def _big_history(n: int = 8) -> list[dict]:
    """n messages, each ~HISTORY_TOKEN_BUDGET/2 tokens, unique M{i}- markers."""
    per_msg_chars = (HISTORY_TOKEN_BUDGET // 2) * 4
    messages = []
    for i in range(n):
        marker = f"M{i}-"
        messages.append(
            {
                "role": "user" if i % 2 == 0 else "assistant",
                "content": marker + "x" * (per_msg_chars - len(marker)),
            }
        )
    return messages


async def _collect(loop, **kwargs):
    return [event async for event in loop.run_stream(**kwargs)]


@pytest.mark.asyncio
async def test_over_budget_history_compacts_with_summary_block(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_AGENT_TOOLS", raising=False)  # plain-chat mode
    llm = RecordingLLM()
    loop = AgentChatLoop(decider=None, llm=llm)
    events = await _collect(loop, messages=_big_history(), tenant_id="tenant-a")

    # Two gateway calls: compaction (non-stream) then synthesis (stream).
    assert len(llm.calls) == 2
    assert llm.calls[0]["stream"] is False
    assert "memory compressor" in llm.calls[0]["prompt"]
    assert "M0-" in llm.calls[0]["prompt"]  # evicted transcript went to summarizer

    synthesis_prompt = llm.calls[1]["prompt"]
    # The loop signals streaming via InferenceContext.stream (not a kwarg).
    assert llm.calls[1]["context"].stream is True
    assert COMPACTION_BLOCK_LABEL in synthesis_prompt
    assert "SUMMARY: prior decisions preserved" in synthesis_prompt
    assert "M0-" not in synthesis_prompt and "M3-" not in synthesis_prompt
    assert "M4-" in synthesis_prompt and "M7-" in synthesis_prompt

    final = events[-1]
    assert final["type"] == "final"
    assert final["answer"] == "final answer"
    assert final["compacted"] is True
    assert final["evictedMessages"] == 4


@pytest.mark.asyncio
async def test_summarizer_failure_falls_back_honestly(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_AGENT_TOOLS", raising=False)
    llm = RecordingLLM(fail_summary=True)
    loop = AgentChatLoop(decider=None, llm=llm)
    events = await _collect(loop, messages=_big_history(), tenant_id="tenant-a")

    synthesis_prompt = llm.calls[1]["prompt"]
    assert COMPACTION_BLOCK_LABEL in synthesis_prompt
    assert "summary unavailable" in synthesis_prompt
    assert "SUMMARY:" not in synthesis_prompt  # never fabricated
    assert not any(e["type"] == "error" for e in events)
    final = events[-1]
    assert final["answer"] == "final answer"
    assert final["compacted"] is True


@pytest.mark.asyncio
async def test_under_budget_is_noop(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_AGENT_TOOLS", raising=False)
    llm = RecordingLLM()
    loop = AgentChatLoop(decider=None, llm=llm)
    messages = [
        {"role": "user", "content": "hello there"},
        {"role": "assistant", "content": "hi, how can I help"},
        {"role": "user", "content": "latest question"},
    ]
    events = await _collect(loop, messages=messages, tenant_id="tenant-a")

    assert len(llm.calls) == 1  # synthesis only — no compaction call
    prompt = llm.calls[0]["prompt"]
    assert COMPACTION_BLOCK_LABEL not in prompt
    assert "hello there" in prompt and "latest question" in prompt
    final = events[-1]
    assert final["compacted"] is False
    assert final["evictedMessages"] == 0


@pytest.mark.asyncio
async def test_run_passthrough_compaction_fields(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_AGENT_TOOLS", raising=False)
    loop = AgentChatLoop(decider=None, llm=RecordingLLM())
    result = await loop.run(messages=_big_history(), tenant_id="tenant-a")
    assert result["answer"] == "final answer"
    assert result["compacted"] is True
    assert result["evictedMessages"] == 4
    assert result["errors"] == []
