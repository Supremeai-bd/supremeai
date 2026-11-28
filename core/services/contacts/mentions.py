"""core/services/contacts/mentions.py — @Phone/@Mail/@Inbox mention routing (T1).

বাংলা: প্ল্যান ধাপ ১ — প্রম্পটের শুরুতে `@Phone`/`@Mail`/`@Inbox` মেনশন
deterministically শনাক্ত করে (a) পরিষ্কার বাকি প্রম্পট, (b) পছন্দ-সূচক
tool/kind হিন্ট দেয়। এটি LLM-আগে নিয়ম-স্তর — routing hint মাত্র,
নির্বাহ-সিদ্ধান্ত আজও governed decider-এর।

Honesty note: ``inbox`` surface-এর tool এখনো চ্যাট-পৃষ্ঠে নেই (T4) — mapping
তবু ঘোষিত, কারণ meta-hint হিসেবে বাহক দরকার; hint কখনো নিজে টুল-নির্বাহ করে না।
"""
from __future__ import annotations

import re

#: প্রম্পটের শুরুতে mention — case-insensitive; `@Phone:`/`@Mail -` জাতীয়
#: যতিচিহ্ন খেয়ে ফেলা হয়।
_MENTION_RE = re.compile(r"^\s*@(phone|mail|inbox)\b[\s:,-]*", re.IGNORECASE)

#: surface → পছন্দ-সূচক governed tool + endpoint-kind filter।
SURFACE_HINTS: dict[str, dict[str, str]] = {
    "phone": {"tool": "contacts_resolve", "kind": "phone"},
    "mail": {"tool": "contacts_resolve", "kind": "mail"},
    "inbox": {"tool": "agent_inbox", "kind": "any"},
}


def extract_mention(prompt: str) -> tuple[str, str] | None:
    """Leading `@Phone/@Mail/@Inbox` → ``(surface, remainder)``; না থাকলে None।"""
    if not isinstance(prompt, str):
        return None
    match = _MENTION_RE.match(prompt)
    if not match:
        return None
    surface = match.group(1).strip().lower()
    remainder = prompt[match.end():].strip()
    return surface, remainder


def surface_hint(surface: str) -> dict[str, str] | None:
    """surface-এর preferred tool/kind hint (meta-event বাহক); অচেনা হলে None।"""
    return SURFACE_HINTS.get(str(surface or "").strip().lower())
