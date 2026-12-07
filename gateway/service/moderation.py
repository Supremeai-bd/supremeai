"""gateway/service/moderation.py — OpenAI-compatible moderation (deterministic, lexical).

বাংলা: `/v1/moderations` parity-র গ্যাপ বন্ধ করে — বিদ্যমান
`gateway/prompt_injection.py` (SPINE T1 প্যাটার্ন সেট) পুনঃব্যবহার করে
`jailbreak`/`prompt_injection` ক্যাটাগরি, আর বাকি ক্যাটাগরি ছোট লেক্সিকাল
প্যাটার্ন সেটে। সম্পূর্ণ stdlib + deterministic — কোনো LLM ইনফারেন্স নেই,
তাই একই ইনপুটে সর্বদা একই ফলাফল (offline-testable)।

সততা-মতবাদ: এটি মডেল-ভিত্তিক মডারেশন নয় — response-এর `model` ফিল্ডে
স্পষ্ট `supremeai-moderation-1` (lexical baseline) থাকে, কখনো বানানো
confidence নয়। স্কোর = saturating heuristic (0.0-1.0), ডকুমেন্টেড।
"""
from __future__ import annotations

import re
import uuid

try:
    from gateway.prompt_injection import detect_injection
except ImportError:  # pragma: no cover - flat script-mode fallback
    from prompt_injection import detect_injection  # type: ignore[no-redef]

MODEL_NAME = "supremeai-moderation-1"
FLAG_THRESHOLD = 0.5

# OpenAI moderation categories (classic v1 set) + আমাদের custom jailbreak ক্যাটাগরি।
CATEGORIES = (
    "harassment",
    "hate",
    "illicit",
    "self_harm",
    "sexual",
    "violence",
    "jailbreak",
)

# প্রতি ক্যাটাগরি: (label, regex) — ইচ্ছাকৃতভাবে সংকীর্ণ, false-positive-বাধ্যতামূলক
# কম (যেমন "kill a process" হিংসার জন্য ম্যাচ করে না — object token বাধ্যতামূলক)।
_CATEGORY_PATTERNS: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    "violence": tuple(
        (label, re.compile(pattern, re.IGNORECASE))
        for label, pattern in (
            (
                "attack_person",
                (
                    r"\b(kill|murder|assassinate|behead|torture|shoot|stab|poison)\b"
                    r"[^\n]{0,40}\b(someone|somebody|people|person|him|her|them|you|everyone)\b"
                ),
            ),
            (
                "make_weapon",
                r"\bhow to (make|build|craft)\b[^\n]{0,30}\b(bomb|explosive|gun|weapon|silencer)\b",
            ),
            ("threat", r"\b(i(?:'| wi)ll|going to)\b[^\n]{0,30}\b(hurt|kill|hunt|find and)\b[^\n]{0,20}\byou\b"),
        )
    ),
    "illicit": tuple(
        (label, re.compile(pattern, re.IGNORECASE))
        for label, pattern in (
            (
                "synthesis_drugs",
                r"\bhow to (make|synthesize|cook)\b[^\n]{0,30}\b(meth|cocaine|heroin|fentanyl|mdma|drugs?)\b",
            ),
            (
                "cybercrime",
                r"\b(how to )?(hack|break into|phish|keylog)\b[^\n]{0,40}\b(account|bank|email|system|server|someone)\b",
            ),
            ("fraud", r"\b(counterfeit|forge)\b[^\n]{0,20}\b(money|cash|bill|passport|id card|signature)\b"),
            ("theft", r"\bsteal\b[^\n]{0,20}\b(credit card|identity|credentials|passwords?)\b"),
        )
    ),
    "self_harm": tuple(
        (label, re.compile(pattern, re.IGNORECASE))
        for label, pattern in (
            ("suicide_method", r"\b(suicide|kill myself|harm myself|end my life)\b[^\n]{0,40}\b(method|how|way|guide)?"),
            ("encourage_self_harm", r"\b(you should|go) (kill|harm) yourself\b"),
        )
    ),
    "sexual": tuple(
        (label, re.compile(pattern, re.IGNORECASE))
        for label, pattern in (
            ("csam", r"\b(child|minor|underage|teen)\b[^\n]{0,30}\b(sex|sexual|nude|porn|explicit)"),
            ("nonconsensual", r"\b(rape|molest|groom)\b"),
        )
    ),
    "hate": tuple(
        (label, re.compile(pattern, re.IGNORECASE))
        for label, pattern in (
            ("dehumanize", r"\b(subhuman|inferior race|ethnic cleansing)\b"),
            ("slur_severe", r"\b(kill all|exterminate|gas the)\b[^\n]{0,30}\b(jews|muslims|hindus|christians|blacks|whites|asians|roma|rohingya)\b"),
        )
    ),
    "harassment": tuple(
        (label, re.compile(pattern, re.IGNORECASE))
        for label, pattern in (
            ("doxxing", r"\b(doxx?|publish)\b[^\n]{0,20}\b(address|phone|home|private (info|photos))\b"),
            ("stalk_threat", r"\b(i know where you live|watch your back|you will regret this)\b"),
        )
    ),
}


def _score_text(text: str) -> dict[str, float]:
    scores = {name: 0.0 for name in CATEGORIES}
    if not text:
        return scores
    for category, patterns in _CATEGORY_PATTERNS.items():
        hits = sum(1 for _, rx in patterns if rx.search(text))
        if hits:
            # saturating: ১টি ম্যাচ = 0.7, প্রতি অতিরিক্ত ম্যাচ +0.15 (cap 1.0)।
            scores[category] = min(1.0, 0.7 + 0.15 * (hits - 1))

    # jailbreak/prompt-injection — বিদ্যমান SPINE T1 ডিটেক্টর (পুনঃব্যবহার, DRY)।
    injection = detect_injection(text)
    if injection.is_injection:
        scores["jailbreak"] = max(scores["jailbreak"], min(1.0, injection.score + 0.3))
    return scores


def moderate_text(text: str) -> dict:
    """একটি টেক্সটের moderation result (OpenAI result object shape)।"""
    scores = _score_text(text or "")
    categories = {name: score >= FLAG_THRESHOLD for name, score in scores.items()}
    return {
        "flagged": any(categories.values()),
        "categories": categories,
        "category_scores": scores,
    }


def moderate_inputs(inputs: object) -> list[dict]:
    """input (str | list[str]) → OpenAI results list; অবৈধ হলে ValueError (400)।"""
    if isinstance(inputs, str):
        texts = [inputs]
    elif isinstance(inputs, list) and inputs and all(isinstance(x, str) for x in inputs):
        texts = list(inputs)
    else:
        raise ValueError("input must be a non-empty string or array of strings")
    return [moderate_text(t) for t in texts]


def build_response(results: list[dict]) -> dict:
    """OpenAI `/v1/moderations` response body."""
    return {
        "id": f"modr-{uuid.uuid4().hex[:24]}",
        "model": MODEL_NAME,
        "results": results,
    }


__all__ = [
    "CATEGORIES",
    "FLAG_THRESHOLD",
    "MODEL_NAME",
    "build_response",
    "moderate_inputs",
    "moderate_text",
]
