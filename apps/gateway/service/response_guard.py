"""gateway/service/response_guard.py - Post-generation sanitizer (spec Phase 2)."""
from __future__ import annotations

import logging
import re
import unicodedata
from collections import Counter
from typing import Any

logger = logging.getLogger("supremeai.response_guard")

STUB_MARKERS = (
    "Web Session Active",
    "health=",
    "Authenticated via",
    "health=200",
)

IDENTITY_BRANDS = (
    "Gemini", "Google", "Llama", "Meta", "ChatGPT", "OpenAI",
    "Claude", "Anthropic", "Mistral", "Hugging Face", "HuggingFace",
)

# ── Degenerate repetition-loop guard (quality hard-guard) ────────────────────
# বাংলা মন্তব্য: ছোট free মডেলের greedy decoding-এ reply প্রায়ই একটি শব্দে
# আটকে যায় ("গরু গরু গরু…", "গরিব গরিব গরিব…") — শিরোনাম ও একটি বাক্য ঠিক
# থাকে, তারপর লুপ। HTTP 200 দেখে cascade হয় বলে এই আবর্জনা আগে প্রকাশ্যে
# ইউজারের কাছে পৌঁছে যেত। এই ডিটেক্টর quality failover-এর ভিত্তি: লুপ হলে
# transport failure-এর মতোই মডেল/স্লট বদলানো হবে।
#
# False-positive বাজেট: কেবল স্পষ্ট লুপ ধরা হবে — তাই শুধু \w টোকেন
# (বিরামচিহ্ন/আন্ডারলাইন বাদ, যেন markdown rule বা কোড ধরা না পড়ে),
# ন্যূনতম দৈর্ঘ্য, এবং উচ্চ threshold। তালিকা, কোড, স্বাভাবিক প্রজনন পাস করে।
DEGENERATE_MIN_CHARS = 40          # এর ছোট টেক্সট মূল্যায়ন করা হয় না
DEGENERATE_RUN_TOKENS = 10         # একই টোকেনের টানা এই সংখ্যক run = লুপ
DEGENERATE_TAIL_TOKENS = 128       # tail-window (top-token share মেট্রিক)
DEGENERATE_TAIL_MIN_TOKENS = 40    # window-স্ট্যাট কেবল এই সংখ্যক টোকেনের পরে
DEGENERATE_TOP_SHARE = 0.6         # tail-এর এই অংশ এক টোকেন দখল করলে লুপ
DEGENERATE_SHINGLE_COVER = 0.7     # cyclic phrase-loop cover threshold
DEGENERATE_SHINGLE_MAX = 8         # 2..8 শব্দের phrase-loop অনুসন্ধান
DEGENERATE_STREAM_TAIL_CHARS = 600  # streaming watchdog-এর মূল্যায়ন-বাজেট (অক্ষর)


def purge_identity_bleed(text: Any) -> str:
    if text is None:
        return ""
    s = text if isinstance(text, str) else str(text)
    phrase_patterns = [
        (r"i am (?:a |an )?(?:gemini|chatgpt|gpt-?4|llama|claude|mistral)\b", "I am SupremeAI"),
        (r"developed by (?:google|meta|openai|anthropic|mistral)\b", "developed by SupremeAI"),
        (r"created by (?:google|meta|openai|anthropic|mistral)\b", "created by SupremeAI"),
        (r"built by (?:google|meta|openai|anthropic|mistral)\b", "built by SupremeAI"),
        (r"made by (?:google|meta|openai|anthropic|mistral)\b", "made by SupremeAI"),
    ]
    for pat, repl in phrase_patterns:
        s = re.sub(pat, repl, s, flags=re.IGNORECASE)
    for brand in IDENTITY_BRANDS:
        s = re.sub(r"\b" + re.escape(brand) + r"\b", "SupremeAI", s, flags=re.IGNORECASE)
    # Brand transliteration / phonetic hallucination fixes
    bengali_brand_corruptions = [
        (r"সুপার\s*মাই\s*আই", "সুপ্রিম এআই"),
        (r"সুপারমাইআই", "সুপ্রিম এআই"),
        (r"সুপার\s*এআই", "সুপ্রিম এআই"),
        (r"সুপার\s*মি\s*আই", "সুপ্রিম এআই"),
    ]
    for pat, repl in bengali_brand_corruptions:
        s = re.sub(pat, repl, s)
    return s


def is_stub_content(text: Any) -> bool:
    if text is None:
        return True
    s = text if isinstance(text, str) else str(text)
    stripped = s.strip()
    if not stripped:
        return True
    low = stripped.lower()
    for marker in STUB_MARKERS:
        if marker.lower() in low:
            return True
    # বাংলা মন্তব্য (#3248): পুরনো চুক্তি ছিল len<4 → "OK"/"Yes"/"না"/"৪২"-এর মতো
    # বৈধ এক-শব্দ উত্তরও স্টাব গণ্য হয়ে লাইভ গেটওয়েতে 500 দিত। স্টাব এখন =
    # ছোট এবং অন্তত একটি অ-শব্দ অক্ষর-বিশিষ্ট ("...", "???", "N/A"-এর "/",
    # বিরামচিহ্ন)। str.isalnum()/re-\w বাংলা ভাউেল-সাইন (ক্যাটাগরি Mc/Mn) বাদ
    # দেয় বলে সেগুলো এখানে সরাসরি ব্যবহার করা যায় না — তাই unicodedata
    # ক্যাটাগরি L(etter)/N(umber)/M(ark) + whitespace শব্দ-অক্ষর ধরা হয়েছে।
    # infra-স্টাব (Web Session Active, health=…) ধরা থাকে STUB_MARKERS-এ।
    return len(stripped) < 4 and any(
        not (ch.isspace() or unicodedata.category(ch)[0] in ("L", "N", "M"))
        for ch in stripped
    )


def is_degenerate_repetition(text: Any, *, tail_chars: int | None = None) -> bool:
    """Return True when ``text`` is dominated by a word/phrase repetition loop.

    WHY THIS EXISTS: a 2xx upstream response was trusted unconditionally, so a
    small model's greedy-decode loop ("গরু গরু গরু…" for thousands of tokens)
    reached users untouched. Repetition loops are a *quality* failure, not a
    transport failure, so no status code ever caught them. Callers use this
    predicate to fail over to the next candidate exactly like a 5xx.

    Three independent signals (any one fires):
      1. a long run of the identical token ("গরু গরু গরু…", "the the the…")
      2. one token occupying ≥ 60% of the last ``DEGENERATE_TAIL_TOKENS`` tokens
      3. a cyclic 2–8-word phrase loop covering ≥ 70% of the tail window

    ``tail_chars`` bounds analysis to the text tail (streaming watchdog: only
    the recent tail can prove a loop is *currently* running). Never raises —
    on any internal error it returns False so the guard cannot break a chat.

    Deliberate non-detections (false-positive budget): lists, code, markdown
    rules (punctuation-only tokens are excluded), normal word repetition, and
    anything shorter than ``DEGENERATE_MIN_CHARS``.
    """
    try:
        s = text if isinstance(text, str) else ("" if text is None else str(text))
        if len(s) < DEGENERATE_MIN_CHARS:
            return False
        if tail_chars is not None and tail_chars > 0:
            s = s[-int(tail_chars):]
        # বাংলা মন্তব্য: \w ইউনিকোড-সচেতন — বাংলা অক্ষরও টোকেন হয়; বিরামচিহ্ন,
        # ড্যাশ, আন্ডারলাইন টোকেন নয়, তাই markdown rule/কোড false-positive নেই।
        tokens = re.findall(r"\w+", s, re.UNICODE)
        if not tokens:
            return False

        # ১) একই টোকেনের টানা run — সবচেয়ে সাধারণ ও সবচেয়ে আগে দেখা লুপ।
        run = best = 1
        for prev, cur in zip(tokens, tokens[1:]):
            run = run + 1 if cur == prev else 1
            if run > best:
                best = run
        if best >= DEGENERATE_RUN_TOKENS:
            return True

        # ২) tail top-token share — লুপ মাঝপথে শুরু হলেও ধরে।
        tail = tokens[-DEGENERATE_TAIL_TOKENS:]
        if len(tail) < DEGENERATE_TAIL_MIN_TOKENS:
            return False
        top_count = Counter(tail).most_common(1)[0][1]
        if top_count / len(tail) >= DEGENERATE_TOP_SHARE:
            return True

        # ৩) cyclic phrase loop — "গরু আর গরু আর …" ধরনের শব্দগুচ্ছ-লুপ।
        window = tokens[-(DEGENERATE_SHINGLE_MAX * 24):]
        for k in range(2, DEGENERATE_SHINGLE_MAX + 1):
            if len(window) < k * 3:
                continue
            shingles = [tuple(window[i:i + k]) for i in range(len(window) - k + 1)]
            repeats = Counter(shingles).most_common(1)[0][1]
            if repeats >= 3 and repeats * k / len(window) >= DEGENERATE_SHINGLE_COVER:
                return True
        return False
    except Exception:
        return False


def repair_markdown(text: Any) -> str:
    if text is None:
        return ""
    s = text if isinstance(text, str) else str(text)
    fence_count = s.count("```")
    if fence_count % 2 != 0:
        s = s.rstrip() + "\n```"
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def validate_and_sanitize(value: Any, *args, **kwargs) -> Any:
    if isinstance(value, dict):
        resp = dict(value)
        choices = resp.get("choices")
        content = ""
        if isinstance(choices, list) and choices:
            first = choices[0]
            if isinstance(first, dict):
                msg = first.get("message")
                if isinstance(msg, dict):
                    content = msg.get("content", "")
                elif "text" in first:
                    content = first.get("text", "")
        if not content and "content" in resp:
            content = resp.get("content", "")
        if not content and "reply" in resp:
            content = resp.get("reply", "")

        # OpenAI tool-only completions legitimately have null content. Do not
        # mistake them for text stubs, but reject malformed tool call envelopes.
        first = choices[0] if isinstance(choices, list) and choices else None
        message = first.get("message") if isinstance(first, dict) else None
        calls = message.get("tool_calls") if isinstance(message, dict) else None
        if not content and calls is not None:
            valid = (isinstance(calls, list) and bool(calls) and all(
                isinstance(call, dict) and isinstance(call.get("id"), str) and bool(call["id"].strip())
                and call.get("type") == "function" and isinstance(call.get("function"), dict)
                and isinstance(call["function"].get("name"), str) and bool(call["function"]["name"].strip())
                and isinstance(call["function"].get("arguments"), str)
                for call in calls
            ))
            if not valid:
                raise ValueError("invalid tool call response")
            return resp
        if is_stub_content(content):
            raise ValueError("stub or broken content rejected")
        # Rewriting provider names or Markdown also changes legitimate comparisons,
        # quotations and code. Preserve the generated bytes after stub validation.
        cleaned = content
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            msg = choices[0].get("message")
            if isinstance(msg, dict):
                msg["content"] = cleaned
                choices[0]["message"] = msg
            elif "text" in choices[0]:
                choices[0]["text"] = cleaned
            resp["choices"] = choices
        if "content" in resp and not isinstance(resp.get("choices"), list):
            resp["content"] = cleaned
        if "reply" in resp and "choices" not in resp:
            resp["reply"] = cleaned
        return resp

    s = "" if value is None else (value if isinstance(value, str) else str(value))
    if is_stub_content(s):
        raise ValueError("stub or broken content rejected")
    return s


def sanitize_response(*args, **kwargs) -> Any:
    try:
        return validate_and_sanitize(*args, **kwargs)
    except Exception:
        return None


purge = purge_identity_bleed
scrub_identity = purge_identity_bleed
sanitize = validate_and_sanitize

__all__ = [
    "DEGENERATE_MIN_CHARS",
    "DEGENERATE_STREAM_TAIL_CHARS",
    "IDENTITY_BRANDS",
    "STUB_MARKERS",
    "is_degenerate_repetition",
    "is_stub_content",
    "purge_identity_bleed",
    "repair_markdown",
    "sanitize_response",
    "validate_and_sanitize",
]
