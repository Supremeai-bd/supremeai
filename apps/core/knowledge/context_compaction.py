"""Active context management: spill + compaction + image-offload + budgets.

DeepSeek Harness-এর compaction/spill প্যাটার্নের নিজস্ব Python বাস্তবায়ন।
SupremeAI-এর বাস্তব জায়গা (প্রস্তাবিত):
  - spill/prune hook   -> apps/core/llm/llm_gateway/ (routing/gateway layer)
  - compaction         -> apps/core/knowledge/context_synthesizer.py-এর পাশে
                          (existing 1k/4k/16k progressive budget-এর ওপর active turn compaction)
  - image budget caps  -> apps/core/llm/llm_gateway/ (request পাঠানোর আগে)

মূল নীতি (dsh-এর শেখা, community bug থেকে):
  - instruction-bearing tool result (skill body ইত্যাদি) কখনো prune/spill করা যাবে না
    যদি caller protected বলে চিহ্নিত করে।
  - storage fail করলেও মূল output মডেলের কাছে টিকে থাকবে (fail-open for data)।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1: default ON,
#     শুধু explicit "0/false/no/off" বন্ধ করে। ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_CONTEXT_ENGINE_ENABLED"


def _feature_enabled() -> bool:
    # বাংলা: default ON (audit P1) — শুধু explicit off বন্ধ করে।
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Optional


# ---------------------------------------------------------------- token estimate
def estimate_tokens(text: str) -> int:
    """সহজ deterministic টোকেন অনুমান (প্রায় 1 token ≈ 4 অক্ষর)।"""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


# ---------------------------------------------------------------- spill
@dataclass
class SpillRecord:
    locator: str
    tool_name: str
    size_chars: int
    created_preview: str = ""


class MemorySpillStorage:
    """Test/local-এর জন্য in-memory spill storage।"""

    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    def put(self, key: str, content: str) -> None:
        self._data[key] = content

    def get(self, key: str) -> str:
        return self._data[key]  # KeyError হলে caller সামলাবে

    def __contains__(self, key: str) -> bool:
        return key in self._data


@dataclass
class SpillResult:
    text_for_model: str
    spilled: bool
    locator: str | None = None


class ToolOutputSpiller:
    """বড় tool output বাইরে রেখে মডেলকে summary + locator দেয়।"""

    PROTECTED_MARKERS = ("SKILL.md", "instruction-bearing")

    def __init__(
        self,
        storage: MemorySpillStorage,
        max_inline_tokens: int = 1_500,
        protected_tools: Sequence[str] = ("skill", "skills"),
        preview_chars: int = 600,
    ) -> None:
        self.storage = storage
        self.max_inline_tokens = max_inline_tokens
        self.protected_tools = tuple(protected_tools)
        self.preview_chars = preview_chars
        self._counter = 0

    def is_protected(self, text: str, tool_name: str) -> bool:
        if tool_name in self.protected_tools:
            return True
        return any(m in text for m in self.PROTECTED_MARKERS)

    def spill_if_needed(self, text: str, tool_name: str = "") -> SpillResult:
        if self.is_protected(text, tool_name) or estimate_tokens(text) <= self.max_inline_tokens:
            return SpillResult(text_for_model=text, spilled=False)
        self._counter += 1
        digest = hashlib.sha256(text.encode()).hexdigest()[:12]
        locator = f"spill://{tool_name or 'tool'}/{digest}-{self._counter}"
        try:
            self.storage.put(locator, text)
        except Exception:
            # Storage fail: মূল output-ই ফেরত (data loss নয়, শুধু token সাশ্রয় মিস)
            return SpillResult(text_for_model=text, spilled=False)
        preview = text[: self.preview_chars]
        tail = text[-200:] if len(text) > self.preview_chars + 200 else ""
        body = (
            f"[spilled tool output locator={locator} chars={len(text)} "
            f"tokens~{estimate_tokens(text)}]\n--- preview (head) ---\n{preview}"
        )
        if tail:
            body += f"\n--- preview (tail) ---\n{tail}"
        body += "\n[retrieve_spilled(locator) দিয়ে পুরো output আনা যাবে]"
        return SpillResult(text_for_model=body, spilled=True, locator=locator)

    def retrieve(self, locator: str) -> str:
        return self.storage.get(locator)


# ---------------------------------------------------------------- messages + compaction
@dataclass
class Message:
    role: str  # system|user|assistant|tool
    content: str
    tool_name: str = ""
    is_image: bool = False
    image_bytes: int = 0

    def tokens(self) -> int:
        return estimate_tokens(self.content) + (200 if self.is_image else 0)


def total_tokens(messages: Sequence[Message]) -> int:
    return sum(m.tokens() for m in messages)


def _head_tail(text: str, keep_head: int = 400, keep_tail: int = 200) -> str:
    if len(text) <= keep_head + keep_tail:
        return text
    removed = len(text) - keep_head - keep_tail
    return (
        text[:keep_head]
        + f"\n[... pruned {removed} chars ...]\n"
        + text[-keep_tail:]
    )


class ToolResultPruner:
    """Compaction-এর আগে বড় tool result ছাঁটাই (dsh pruner-এর আদলে)।"""

    def __init__(self, max_tool_tokens: int = 1_200, protected_tools: Sequence[str] = ("skill", "skills")):
        self.max_tool_tokens = max_tool_tokens
        self.protected_tools = tuple(protected_tools)

    def prune(self, messages: list[Message]) -> list[Message]:
        out: list[Message] = []
        for m in messages:
            if (
                m.role == "tool"
                and m.tool_name not in self.protected_tools
                and "SKILL.md" not in m.content
                and m.tokens() > self.max_tool_tokens
            ):
                out.append(Message(role=m.role, content=_head_tail(m.content), tool_name=m.tool_name))
            else:
                out.append(m)
        return out


def default_summarizer(messages: Sequence[Message]) -> str:
    """Deterministic extractive summarizer (LLM ছাড়া test-যোগ্য)।"""
    lines: list[str] = []
    for m in messages:
        head = m.content.strip().splitlines()[0] if m.content.strip() else ""
        if head:
            lines.append(f"- [{m.role}] {head[:160]}")
    return "সংক্ষিপ্তসার (compaction):\n" + "\n".join(lines[:20])


@dataclass
class CompactionResult:
    messages: list[Message]
    compacted: bool
    tokens_before: int
    tokens_after: int
    events: list[dict[str, Any]] = field(default_factory=list)


class Compactor:
    """Token pressure বাড়লে পুরনো history সামারাইজ করে (lock-bracket সহ demo)।"""

    def __init__(
        self,
        token_budget: int = 16_000,
        keep_recent: int = 6,
        pruner: ToolResultPruner | None = None,
        summarizer: Callable[[Sequence[Message]], str] = default_summarizer,
    ) -> None:
        self.token_budget = token_budget
        self.keep_recent = keep_recent
        self.pruner = pruner or ToolResultPruner()
        self.summarizer = summarizer

    def compact_if_needed(self, messages: Sequence[Message]) -> CompactionResult:
        before = total_tokens(messages)
        events: list[dict[str, Any]] = []
        if before <= self.token_budget:
            return CompactionResult(list(messages), False, before, before, events)

        events.append({"type": "compaction/start", "tokens": before})
        # ধাপ ১: আগে tool-result pruning (dsh-এর মতো: summary-এর আগেই কমানো)
        pruned = self.pruner.prune(list(messages))
        if total_tokens(pruned) <= self.token_budget:
            events.append({"type": "compaction/end", "via": "prune-only"})
            return CompactionResult(pruned, True, before, total_tokens(pruned), events)

        # ধাপ ২: system message আলাদা রেখে পুরনো অংশ সামারাইজ।
        # এখনো budget-এর ওপরে থাকলে recent রাখার সংখ্যা কমিয়ে আবার fold করা হয়
        # (একবারে সব সামারাইজ করে placeholder বানানো হয় না — বাস্তব recent context টেকে)।
        system = [m for m in pruned if m.role == "system"]
        rest = [m for m in pruned if m.role != "system"]
        keep = self.keep_recent
        while True:
            cut = max(0, len(rest) - keep)
            if cut == 0:
                events.append({"type": "compaction/end", "via": "noop-no-safe-range"})
                return CompactionResult(pruned, False, before, total_tokens(pruned), events)
            summary_text = self.summarizer(rest[:cut])
            summary_msg = Message(role="user", content=summary_text)  # checkpoint source-এর আদলে
            new_messages = system + [summary_msg] + rest[cut:]
            if total_tokens(new_messages) <= self.token_budget or keep <= 1:
                break
            keep -= 1
        # এখনো ওপরে থাকলে সবচেয়ে বড় non-system message (সাধারণত summary) ধাপে ধাপে ছাঁটুন —
        # budget হলো hard limit, summary-এর দৈর্ঘ্য budget-এর বাইরে যেতে পারবে না।
        guard = 0
        while total_tokens(new_messages) > self.token_budget and guard < 50:
            guard += 1
            candidates = [(m.tokens(), i) for i, m in enumerate(new_messages) if m.role != "system"]
            if not candidates:
                break
            _, idx = max(candidates)
            target = new_messages[idx]
            if len(target.content) <= 120:
                # আর ছাঁটা যায় না — এই message বাদ দিয়ে summary-টাই রাখুন (system+summary ন্যূনতম)
                if idx == 0 or len(new_messages) <= 2:
                    break
                new_messages.pop(idx)
                continue
            new_messages[idx] = Message(
                role=target.role,
                content=_head_tail(target.content, keep_head=max(80, len(target.content) // 2), keep_tail=80),
                tool_name=target.tool_name,
                is_image=target.is_image,
                image_bytes=target.image_bytes,
            )
        events.append({"type": "compaction/summary", "folded": cut, "keep_recent": keep})
        events.append({"type": "compaction/end", "via": "summary"})
        return CompactionResult(new_messages, True, before, total_tokens(new_messages), events)


# ---------------------------------------------------------------- image offload + budget caps
@dataclass
class ImageMeta:
    width: int
    height: int
    byte_size: int


class ImageBudgetExceeded(ValueError):
    pass


@dataclass(frozen=True)
class ImageBudgetCaps:
    max_request_images: int = 8
    request_image_pixel_budget: int = 12_000_000
    request_image_max_dimension: int = 4096
    request_image_max_bytes: int = 5_000_000

    def validate(self, images: Sequence[ImageMeta]) -> None:
        """Request পাঠানোর/encode করার আগেই cap check (pre-allocation)।"""
        if len(images) > self.max_request_images:
            raise ImageBudgetExceeded(f"images={len(images)} > max {self.max_request_images}")
        total_px = 0
        for im in images:
            if max(im.width, im.height) > self.request_image_max_dimension:
                raise ImageBudgetExceeded(f"dimension {im.width}x{im.height} > {self.request_image_max_dimension}")
            if im.byte_size > self.request_image_max_bytes:
                raise ImageBudgetExceeded(f"bytes {im.byte_size} > {self.request_image_max_bytes}")
            total_px += im.width * im.height
        if total_px > self.request_image_pixel_budget:
            raise ImageBudgetExceeded(f"pixels {total_px} > {self.request_image_pixel_budget}")


def offload_rejected_images(
    messages: Sequence[Message], route_accepts_image: bool
) -> tuple[list[Message], bool]:
    """ভিশন route ছবি reject করলে placeholder দিয়ে টেক্সট turn বাঁচানো।"""
    if route_accepts_image:
        return list(messages), False
    out: list[Message] = []
    changed = False
    for m in messages:
        if m.is_image:
            out.append(
                Message(
                    role=m.role,
                    content=f"[image omitted: route rejected image ({m.image_bytes} bytes). "
                    f"মডেল শুধু টেক্সট তথ্য দিয়ে চালিয়ে যাবে।]",
                )
            )
            changed = True
        else:
            out.append(m)
    return out, changed


# ---------------------------------------------------------------- progressive disclosure (existing pattern-এর compatible helper)
STAGE_BUDGETS = {"discovery": 1_000, "activation": 4_000, "full": 16_000}


def fit_context(stage: str, text: str) -> str:
    """ContextSynthesizer-এর 1k/4k/16k progressive disclosure-এর local analogue।"""
    budget = STAGE_BUDGETS.get(stage, STAGE_BUDGETS["full"])
    if estimate_tokens(text) <= budget:
        return text
    marker = "\n[... stage budget-এ fit করতে কাটা হয়েছে ...]"
    # marker-এর token-ও budget-এর ভেতরেই গুনতে হবে (নইলে শেষে সামান্য ওপরে যায়)
    allowed_chars = max(0, budget * 4 - len(marker) - 4)
    return text[:allowed_chars] + marker
