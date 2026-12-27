"""Verified-experience → skip-upstream সিদ্ধান্তের bridge (Tiny Brain, stdlib-only)।

বাংলা: `experience_store.recall()` tenant-scoped verified strategy ফেরত দেয়
(`advisory_only: True` চুক্তিতে), আর semantic planner সেটা score-এ ব্যবহার করে।
কিন্তু "verified experience যথেষ্ট শক্তিশালী হলে upstream LLM call skip করা যায়"
— এই একক, স্পষ্ট সিদ্ধান্তটা কোথাও ছিল না। এই module সেই সিদ্ধান্তটাই testable
helper হিসেবে দেয় (Part 6, adoption):

- hit শুধু তখনই: recommended strategy আছে, similarity ≥ `min_similarity`
  (default 0.5 — recall-এর grouping floor 0.25-এর চেয়ে শক্তিশালী, কারণ skip
  মানে টাকা বাঁচানো, ভুল হলে মান ঝুঁকি), আর verified successes > failures;
- কোনো ক্ষেত্রেই brain নিজে execution authority হয় না — skip করার সিদ্ধান্ত
  caller-এর policy; helper শুধু verified-hit টা নির্ভুলভাবে চেনে।

Stdlib-only — isolated Tiny Brain image-এও চলবে।
"""

from __future__ import annotations

from typing import Any

DEFAULT_MIN_SIMILARITY = 0.5


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def verified_hit(guidance: Any, *, min_similarity: float = DEFAULT_MIN_SIMILARITY) -> dict[str, Any] | None:
    """Recall guidance থেকে skip-upstream-যোগ্য verified hit — না থাকলে None।"""
    if not isinstance(guidance, dict):
        return None
    recommended = guidance.get("recommended_strategy")
    if not isinstance(recommended, dict):
        return None
    similarity = recommended.get("similarity")
    if not _is_number(similarity) or float(similarity) < min_similarity:
        return None
    successes = recommended.get("verified_successes")
    failures = recommended.get("verified_failures")
    if not _is_number(successes) or not _is_number(failures):
        return None
    if not (int(successes) > int(failures) >= 0):
        return None
    strategy = recommended.get("strategy")
    if not isinstance(strategy, dict):
        return None
    key = str(strategy.get("key") or "")
    if not key:
        return None
    steps = strategy.get("steps")
    evidence_refs = recommended.get("evidence_refs")
    return {
        "strategy_key": key,
        "steps": list(steps) if isinstance(steps, list) else [],
        "similarity": float(similarity),
        "verified_successes": int(successes),
        "verified_failures": int(failures),
        "evidence_refs": list(evidence_refs) if isinstance(evidence_refs, list) else [],
    }


def should_skip_upstream(guidance: Any, *, min_similarity: float = DEFAULT_MIN_SIMILARITY) -> bool:
    """Verified experience যথেষ্ট শক্তিশালী হলে True — caller এই policy প্রয়োগ করে।"""
    return verified_hit(guidance, min_similarity=min_similarity) is not None


def avoided_strategy_keys(guidance: Any) -> tuple[str, ...]:
    """Recall-এর avoid তালিকা থেকে strategy key গুলো (defensive, অকার্যকর হলে খালি)।"""
    if not isinstance(guidance, dict):
        return ()
    avoided = guidance.get("avoid_strategies")
    if not isinstance(avoided, list):
        return ()
    keys: list[str] = []
    for item in avoided:
        if isinstance(item, dict):
            strategy = item.get("strategy")
            if isinstance(strategy, dict):
                key = str(strategy.get("key") or "")
                if key and key not in keys:
                    keys.append(key)
    return tuple(keys)
