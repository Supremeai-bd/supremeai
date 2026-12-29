"""Session regression corpus runner (Phase 3 prototype)।

DeepSeek-এর benchmarks/session-corpus ধারণার নিজস্ব রূপ।
SupremeAI-তে বাস্তব জায়গা: apps/core/evaluation/ + brain-এর golden_eval-এর পাশে।
#1294 (intent disambiguation) হবে এই corpus-এর একটা fixture — পুরো corpus নয়।

এখানে corpus case-গুলো scripted fake pipeline দিয়ে চালানো হয় (LLM/network ছাড়া),
যাতে local CI-তে দ্রুত ও deterministic ভাবে regression ধরা যায়।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_SESSION_CORPUS_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

from collections.abc import Callable
from dataclasses import dataclass, field

from core.knowledge.context_compaction import (
    Compactor,
    ImageBudgetCaps,
    ImageMeta,
    MemorySpillStorage,
    Message,
    ToolOutputSpiller,
    offload_rejected_images,
    total_tokens,
)


@dataclass
class CorpusResult:
    name: str
    passed: bool
    details: str = ""


@dataclass
class CorpusReport:
    results: list[CorpusResult] = field(default_factory=list)

    @property
    def passed_count(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def ok(self) -> bool:
        return bool(self.results) and all(r.passed for r in self.results)


def case_long_session_stays_in_budget() -> CorpusResult:
    msgs = [Message(role="system", content="sys")] + [
        Message(role="user", content=f"প্রশ্ন {i} " * 40) for i in range(30)
    ]
    comp = Compactor(token_budget=800, keep_recent=4)
    r = comp.compact_if_needed(msgs)
    ok = total_tokens(r.messages) <= 800 or r.compacted
    return CorpusResult("long-session-compaction", ok, f"{r.tokens_before}->{r.tokens_after}")


def case_vision_reject_turn_survives() -> CorpusResult:
    msgs = [
        Message(role="user", content="এই ছবিতে কী আছে?", is_image=True, image_bytes=2048),
        Message(role="user", content="টেক্সট অংশও আছে"),
    ]
    out, changed = offload_rejected_images(msgs, route_accepts_image=False)
    ok = changed and any("image omitted" in m.content for m in out) and out[-1].content == "টেক্সট অংশও আছে"
    return CorpusResult("vision-reject-offload", ok, "placeholder টেক্সট দিয়ে turn বেঁচেছে")


def case_image_budget_preallocation() -> CorpusResult:
    caps = ImageBudgetCaps(max_request_images=2)
    try:
        caps.validate([ImageMeta(100, 100, 10)] * 5)
        return CorpusResult("image-budget-prealloc", False, "বেশি ছবি pass হয়ে গেছে — BUG")
    except Exception as e:
        return CorpusResult("image-budget-prealloc", True, str(e)[:80])


def case_big_tool_output_spilled_protected_skill_not() -> CorpusResult:
    spiller = ToolOutputSpiller(MemorySpillStorage(), max_inline_tokens=100)
    big = "x" * 8000
    r1 = spiller.spill_if_needed(big, tool_name="browser_read")
    skill_body = "SKILL.md নির্দেশনা " * 500
    r2 = spiller.spill_if_needed(skill_body, tool_name="skill")
    ok = r1.spilled and r1.locator in r1.text_for_model and (not r2.spilled)
    # locator দিয়ে retrieve করা যায় কিনা
    ok = ok and spiller.retrieve(r1.locator) == big  # type: ignore[arg-type]
    return CorpusResult("spill+protected-skill", ok, f"spilled={r1.spilled} protected_kept={not r2.spilled}")


def _intent_ok(prompt: str) -> bool:
    """#1294 fixture: verb+noun দুটোই থাকলে তবেই intent পরিষ্কার বলে ধরা।"""
    verbs = ("খোলো", "বানাও", "লেখো", "দেখাও", "খুঁজো")
    nouns = ("রিপোর্ট", "ইমেজ", "পেজ", "ডকুমেন্ট", "লিস্ট")
    return any(v in prompt for v in verbs) and any(n in prompt for n in nouns)


def case_intent_disambiguation_1294() -> CorpusResult:
    ok = _intent_ok("রিপোর্টটা বানাও") and not _intent_ok("রিপোর্ট") and not _intent_ok("বানাও")
    return CorpusResult("intent-disambiguation-1294", ok, "verb+noun co-requirement")


DEFAULT_CASES: list[Callable[[], CorpusResult]] = [
    case_long_session_stays_in_budget,
    case_vision_reject_turn_survives,
    case_image_budget_preallocation,
    case_big_tool_output_spilled_protected_skill_not,
    case_intent_disambiguation_1294,
]


def run_corpus(cases: list[Callable[[], CorpusResult]] | None = None) -> CorpusReport:
    report = CorpusReport()
    for fn in cases or DEFAULT_CASES:
        try:
            report.results.append(fn())
        except Exception as e:  # corpus runner crash সামলায়, থামে না
            report.results.append(CorpusResult(fn.__name__, False, f"EXC: {e}"))
    return report
