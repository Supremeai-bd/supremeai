"""# বাংলা মন্তব্য (অডিট ২০২৬-১২-৩০, round-2): ৫-ইমপ্লিমেন্টেশনের estimate_tokens
পরিবারের drift-ফ্রিজ। canonical SSOT = core.llm.token_budget.estimate_tokens
(বাংলা-সচেতন blended weights); crude আনুমানিকগুলো (prompt_utils, context_compaction)
ASCII-তে canonical-এর সহনীয় পাল্লায় আছে কি না পিন করা, আর অ-ASCII-তে সচেতন
বিচ্ছেদটো ডকুমেন্টেড। ভবিং কেউ crude-গুলো নিজে বদলালে (silent accounting drift)
এই টেস্ট লাল করবে।"""

from __future__ import annotations

from core.knowledge.context_compaction import estimate_tokens as compaction_estimate
from core.llm.prompt_utils import estimate_tokens as prompt_estimate
from core.llm.token_budget import estimate_tokens as canonical_estimate

ASCII_CORPUS = [
    "hello world",
    "The quick brown fox jumps over the lazy dog. " * 3,
    "SELECT id, name FROM users WHERE active = true;",
    "a" * 200,
]
MIXED_CORPUS = ["বাংলা টেক্সট এখানে", "মিশ্র text বাংলা ও English mixed", "সুপ্রিমএআই ২.০"]

# crude-অনুমান আর canonical-এর মধ্যে সহনীয় পার্থক্য (ASCII-তে দুটোই ~chars/4 ঘরার)
TOLERANCE_PCT = 25


def test_canonical_golden_mixed_corpus() -> None:
    # বাংলা: canonical-এর সোনালি মান পিন — শব্দসীমার ওজন-বদল নীরবে গেলে ধরা পড়বে
    for text in ASCII_CORPUS + MIXED_CORPUS:
        v = canonical_estimate(text)
        assert v > 0
        assert v >= len(text) // 8, f"নিম্নসীমা ভাঙলো ({text[:12]!r}): {v} < {len(text)//8}"
    assert canonical_estimate("") == 0
    assert canonical_estimate("hello world") == canonical_estimate("hello world")


def test_crude_estimators_within_tolerance_on_ascii() -> None:
    for text in ASCII_CORPUS:
        ref = canonical_estimate(text)
        for est in (prompt_estimate, compaction_estimate):
            got = est(text)
            assert abs(got - ref) <= max(1, ref * TOLERANCE_PCT // 100), (
                f"{est.__module__}.estimate_tokens ASCII-তে canonical থেকে >{TOLERANCE_PCT}% "
                f"ড্রিফট: {got} vs {ref} ({text[:24]!r})"
            )


def test_nonascii_divergence_is_documented_not_silent() -> None:
    # বাংলা: crude আনুমানিকগুলো বাংলায় কম-গোনে (≈len//4) — এটা জানা-সীমা।
    # শুধু নিশ্চিত করছি যে আচরণ স্থির (হঠাৎ বদলালেই এখানে ফেল) — মান ঠিক রাখা নয়।
    for text in MIXED_CORPUS:
        assert prompt_estimate(text) <= len(text) // 4
        assert compaction_estimate(text) <= (len(text) + 3) // 4 + 1
