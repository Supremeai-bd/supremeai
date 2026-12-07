"""gateway/service/openai_input.py — OpenAI `input` ফিল্ডের একক ভ্যালিডেশন।

বাংলা (duplicate-regression guard, 2026-12-07): embeddings ও moderation দুই
endpoint-ই একই OpenAI semantics মানে — ``input`` = string বা string[]। এই
ব্লক আগে দুই জায়গায় কপি হয়ে ছিল (jscpd ধরেছে); এখানে একবার লেখা, সব
প্যারামিটার-ফ্রি import দিয়ে পুনঃব্যবহার। অবৈধ টাইপ কখনো নীরবে গ্রহণ হয় না —
ValueError (route-এ 400)।
"""
from __future__ import annotations

__all__ = ["normalize_text_inputs"]


def normalize_text_inputs(inputs: object) -> list[str]:
    """``input`` (str | list[str]) → list[str]; অন্য কিছু ValueError (400-এর যোগ্য)।"""
    if isinstance(inputs, str):
        return [inputs]
    if isinstance(inputs, list) and inputs and all(isinstance(x, str) for x in inputs):
        return list(inputs)
    raise ValueError("input must be a non-empty string or array of strings")
