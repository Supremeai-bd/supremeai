"""LLM-backed compaction summarizer (সংরক্ষিত extractive summarizer-এর ওপর production স্তর)।

Compactor-এর summarizer callable হিসেবে বসে। LLM call fail করলে extractive
fallback-এ ফিরে যায় — compaction কখনো পুরো turn আটকায় না।

বাস্তব wire: complete_fn হলো llm_gateway-এর complete() (apps/core/llm/llm_gateway/) —
এই module gateway-কে import করে না, callable-ই seam।
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence

from core.knowledge.context_compaction import Message, default_summarizer, estimate_tokens

logger = logging.getLogger(__name__)


class LLMBackedSummarizer:
    def __init__(self, complete_fn: Callable[[str], str], max_summary_tokens: int = 1200):
        self.complete_fn = complete_fn
        self.max_summary_tokens = max_summary_tokens

    def __call__(self, messages: Sequence[Message]) -> str:
        transcript = "\n".join(f"[{m.role}] {m.content[:800]}" for m in messages)
        prompt = (
            "নিচের কথোপকথনের অংশ সংক্ষেপ করুন। সিদ্ধান্ত, সংখ্যা, নাম ও খোলা প্রশ্ন "
            "অবশ্যই রাখুন; অপ্রয়োজনীয় পুনরাবৃত্তি বাদ দিন।\n\n" + transcript
        )
        try:
            out = self.complete_fn(prompt)
        except Exception as e:  # LLM fail = extractive fallback, turn মরবে না
            logger.warning("compaction summarizer LLM fail, extractive fallback: %s", e)
            return default_summarizer(messages)
        # summary-ও budget-এর ভেতরে রাখা (Compactor-এর hard squeeze-এর আগেই)
        if estimate_tokens(out) > self.max_summary_tokens:
            max_chars = self.max_summary_tokens * 4
            out = out[:max_chars]
        return out
