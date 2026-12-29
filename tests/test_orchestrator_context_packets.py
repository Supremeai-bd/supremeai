"""Objective context packets (Decepticon #2 adapted) for the chat orchestrator.

বাংলা: continuity-র ভেতরে objective packet — system pinned, পুরনো turn summary
block-এ fold, সাম্প্রতিক turn হুবহু; brain tier অনুযায়ী budget। Canonical
flag OFF হলে chat handler-এর prompt আগের মতোই (পুরো no-op)।
"""

from __future__ import annotations

import asyncio

from core.llm.prompt_utils import COMPACTION_BLOCK_LABEL
from core.orchestration.context_packets import (
    build_objective_packet,
    context_packets_enabled,
)


def _msgs(n: int, chars: int = 1200) -> list[dict]:
    return [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"turn-{i} " + ("x" * chars)}
        for i in range(n)
    ]


def test_under_budget_is_identity():
    packet = build_objective_packet(
        [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi there"}],
        current_prompt="next question",
        tier="balanced",
    )
    assert packet.compacted is False
    assert packet.evicted_count == 0
    assert packet.fallback is False
    assert packet.messages[-1] == {"role": "user", "content": "next question"}
    assert packet.prompt_text.endswith("user: next question")


def test_over_budget_fast_compacts_with_pinned_system():
    history = [{"role": "system", "content": "pin me"}] + _msgs(20)
    packet = build_objective_packet(history, current_prompt="current question", tier="fast")
    assert packet.compacted is True
    assert packet.evicted_count > 0
    assert packet.tokens_after < packet.tokens_before
    # Pinned system first, summary block right after it.
    assert packet.messages[0] == {"role": "system", "content": "pin me"}
    assert COMPACTION_BLOCK_LABEL in packet.messages[1]["content"]
    # Current prompt survives verbatim as the final turn.
    assert packet.messages[-1] == {"role": "user", "content": "current question"}


def test_tier_budgets_differ():
    history = _msgs(20)  # ~6k tokens: over fast (4k), under balanced/reasoning
    assert build_objective_packet(history, tier="fast").compacted is True
    assert build_objective_packet(history, tier="balanced").compacted is False
    assert build_objective_packet(history, tier="reasoning").compacted is False


def test_unknown_tier_defaults_to_balanced():
    packet = build_objective_packet(_msgs(2), tier="turbo")
    assert packet.tier == "balanced"
    assert build_objective_packet(_msgs(2), tier=None).tier == "balanced"
    assert build_objective_packet(_msgs(2), tier=42).tier == "balanced"


def test_recent_turns_survive_verbatim():
    history = _msgs(24)
    packet = build_objective_packet(history, current_prompt="now", tier="fast")
    assert packet.compacted is True
    rendered = packet.prompt_text
    # Last 4 history turns are plan-protected; all must survive verbatim.
    for i in range(20, 24):
        assert f"turn-{i} " in rendered


def test_custom_summarizer_used():
    seen: dict = {}

    def summarizer(evicted):
        seen["evicted"] = len(evicted)
        return "CUSTOM SUMMARY"

    packet = build_objective_packet(
        _msgs(20), current_prompt="q", tier="fast", summarizer=summarizer
    )
    assert packet.compacted is True
    assert seen["evicted"] > 0
    assert "CUSTOM SUMMARY" in packet.prompt_text


def test_summarizer_failure_falls_back_to_identity():
    def boom(_evicted):
        raise RuntimeError("summarizer down")

    history = _msgs(20)
    packet = build_objective_packet(history, current_prompt="q", tier="fast", summarizer=boom)
    assert packet.fallback is True
    assert packet.compacted is False
    assert "turn-0 " in packet.prompt_text
    assert packet.messages[-1]["content"] == "q"


def test_bad_history_items_filtered():
    packet = build_objective_packet(
        [{"role": "user", "content": 123}, "junk", {"content": "ok turn"}, None, 42],
        current_prompt="q",
    )
    contents = [m["content"] for m in packet.messages]
    assert contents == ["ok turn", "q"]


def test_context_packets_enabled_flag(monkeypatch):
    # বাংলা (২০২৬-১২-২৯ audit P1): default ON — unset হলে True, explicit off-এ False।
    monkeypatch.delenv("SUPREMEAI_CONTEXT_ENGINE_ENABLED", raising=False)
    assert context_packets_enabled() is True
    monkeypatch.setenv("SUPREMEAI_CONTEXT_ENGINE_ENABLED", "1")
    assert context_packets_enabled() is True
    monkeypatch.setenv("SUPREMEAI_CONTEXT_ENGINE_ENABLED", "yes")
    assert context_packets_enabled() is True
    monkeypatch.setenv("SUPREMEAI_CONTEXT_ENGINE_ENABLED", "0")
    assert context_packets_enabled() is False


class _FakeGateway:
    def __init__(self) -> None:
        self.seen_prompt: str | None = None

    async def acompletion(self, prompt=None, context=None, **_kw):
        self.seen_prompt = prompt
        return {"success": True, "text": "ok"}


def _dispatch_chat(monkeypatch, *, enabled: bool):
    from core.orchestration.contracts import Capability, ConversationCommand
    from core.orchestration.conversation_orchestrator import (
        ConversationOrchestrator,
        _chat_handler,
    )

    fake = _FakeGateway()
    monkeypatch.setattr("core.llm.llm_gateway.llm_gateway", fake)
    if enabled:
        monkeypatch.setenv("SUPREMEAI_CONTEXT_ENGINE_ENABLED", "1")
    else:
        # বাংলা: default ON হয়ে যাওয়ায় flag-off অবস্থা এখন explicit "0" দিয়ে বোঝানো হয়।
        monkeypatch.setenv("SUPREMEAI_CONTEXT_ENGINE_ENABLED", "0")
    runtime = ConversationOrchestrator()
    runtime.register(Capability("chat", "low", _chat_handler))
    history = [{"role": "system", "content": "pin me"}] + _msgs(20)
    cmd = ConversationCommand(
        "current question",
        "u1",
        "t1",
        metadata={"capability": "chat", "history": history, "tier": "fast"},
    )
    result = asyncio.run(runtime.dispatch(cmd))
    assert result.status == "completed"
    return fake.seen_prompt


def test_chat_handler_packet_wiring_flag_on(monkeypatch):
    prompt = _dispatch_chat(monkeypatch, enabled=True)
    assert prompt is not None
    assert COMPACTION_BLOCK_LABEL in prompt
    assert "pin me" in prompt
    assert prompt.rstrip().endswith("user: current question")


def test_chat_handler_packet_wiring_flag_off_is_identity(monkeypatch):
    prompt = _dispatch_chat(monkeypatch, enabled=False)
    assert prompt == "current question"
