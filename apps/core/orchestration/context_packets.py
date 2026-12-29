"""Objective context packets for governed chat dispatch.

বাংলা (Decepticon #2 adapted): প্রতিটি objective সম্পূর্ণ fresh context-এ
চালানো SupremeAI-এর জন্য নয় — এখানে continuity-ই product (memory +
experience learning)। তাই adaptation হলো session-এর ভেতরে objective
packet: system বার্তা pinned, পুরনো turn গুলো canonical compaction দিয়ে
summary block-এ fold, সাম্প্রতিক turn হুবহু। Budget brain tier অনুযায়ী
(fast/balanced/reasoning/human_review — brain schemas-এর একই tier নাম)।
Deterministic: LLM summary call নেই, extractive summarizer canonical
`default_summarizer`; কোনো failure-এ identity packet-এ fallback (turn
কখনো আটকায় না)। Gate: canonical flag SUPREMEAI_CONTEXT_ENGINE_ENABLED
(default OFF → পুরো no-op, আগের আচরণ হুবহু)।
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.knowledge.context_compaction import FEATURE_FLAG, Message, default_summarizer
from core.llm.prompt_utils import (
    COMPACTION_BLOCK_LABEL,
    COMPACTION_SUMMARY_CHAR_CAP,
    estimate_messages_tokens,
    plan_history_compaction,
)


def context_packets_enabled() -> bool:
    """Canonical context-engine flag (same gate as agent-loop compaction)."""
    # বাংলা: default ON (audit P1) — শুধু explicit off বন্ধ করে।
    return os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")


@dataclass(frozen=True)
class TierBudget:
    trigger_tokens: int
    keep_last: int


TIER_BUDGETS: dict[str, TierBudget] = {
    "fast": TierBudget(trigger_tokens=4_000, keep_last=6),
    "balanced": TierBudget(trigger_tokens=8_000, keep_last=10),
    "reasoning": TierBudget(trigger_tokens=16_000, keep_last=16),
    "human_review": TierBudget(trigger_tokens=16_000, keep_last=16),
}
DEFAULT_TIER = "balanced"


@dataclass(frozen=True)
class ObjectivePacket:
    messages: tuple[dict[str, Any], ...]
    prompt_text: str
    compacted: bool
    evicted_count: int
    tokens_before: int
    tokens_after: int
    tier: str
    fallback: bool = False


Summarizer = Callable[[Sequence[dict[str, Any]]], str]


def _normalize(messages: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(messages, Sequence) or isinstance(messages, (str, bytes)):
        return out
    for m in messages:
        if not isinstance(m, Mapping):
            continue
        content = m.get("content")
        if not isinstance(content, str):
            continue
        role = m.get("role")
        out.append(
            {"role": role if isinstance(role, str) and role else "user", "content": content}
        )
    return out


def _render(messages: Sequence[dict[str, Any]]) -> str:
    return "\n".join(f"{m['role']}: {m['content']}" for m in messages)


def _identity(
    base: list[dict[str, Any]], tier: str, tokens: int, *, fallback: bool = False
) -> ObjectivePacket:
    return ObjectivePacket(
        messages=tuple(base),
        prompt_text=_render(base),
        compacted=False,
        evicted_count=0,
        tokens_before=tokens,
        tokens_after=tokens,
        tier=tier,
        fallback=fallback,
    )


def build_objective_packet(
    messages: Any,
    *,
    current_prompt: str = "",
    tier: Any = None,
    summarizer: Summarizer | None = None,
) -> ObjectivePacket:
    """Build the objective packet for one chat turn (pure, never raises).

    `messages` is caller history (dicts with role/content); `current_prompt`
    is appended as the final user turn. Unknown/missing tier → balanced.
    System messages stay pinned (canonical plan never evicts them); the
    summary block lands right after the leading system messages.
    """
    effective_tier = tier if isinstance(tier, str) and tier in TIER_BUDGETS else DEFAULT_TIER
    budget = TIER_BUDGETS[effective_tier]
    base = _normalize(messages)
    if current_prompt:
        base.append({"role": "user", "content": current_prompt})
    tokens_before = estimate_messages_tokens(base)
    if tokens_before <= budget.trigger_tokens:
        return _identity(base, effective_tier, tokens_before)
    try:
        kept, evicted = plan_history_compaction(
            base, token_budget=budget.trigger_tokens, keep_last=budget.keep_last
        )
        if not evicted:
            # Nothing safe to fold (protected tail alone exceeds budget):
            # identity — downstream hard caps own that case, honestly.
            return _identity(base, effective_tier, tokens_before)
        if summarizer is not None:
            summary = summarizer(evicted)
        else:
            summary = default_summarizer(
                [Message(role=m["role"], content=m["content"]) for m in evicted]
            )
        summary = str(summary)[:COMPACTION_SUMMARY_CHAR_CAP]
        block = {"role": "system", "content": f"{COMPACTION_BLOCK_LABEL}\n{summary}"}
        insert_at = 0
        for m in kept:
            if m.get("role") == "system":
                insert_at += 1
            else:
                break
        packet_messages = [*kept[:insert_at], block, *kept[insert_at:]]
        return ObjectivePacket(
            messages=tuple(packet_messages),
            prompt_text=_render(packet_messages),
            compacted=True,
            evicted_count=len(evicted),
            tokens_before=tokens_before,
            tokens_after=estimate_messages_tokens(packet_messages),
            tier=effective_tier,
        )
    except Exception:  # noqa: BLE001 — packet build must never block the turn
        return _identity(base, effective_tier, tokens_before, fallback=True)
