"""core/services/contacts/alias_graph.py — Deterministic relationship-alias graph.

বাংলা (T1): "mom"-এর মতো সম্পর্ক-শব্দকে ইউজারের ভাষার বিকল্প রূপে মেলানোর
নিয়ম-ভিত্তিক গ্রাফ — LLM-এর হাতে নয় (প্ল্যান ধাপ ২: Relationship Alias Mapping)।
প্রতিটি গ্রুপ = এক সম্পর্কের সব পরিচিত রূপ (EN + Banglish + বাংলা লিপি)।

চুক্তি: শুধু pure function — কোনো I/O, কোনো LLM, কোনো randomness।
"""
from __future__ import annotations

import os
import re
import unicodedata

#: নাম-নরমালাইজ: বাংলা লিপি অক্ষত থাকে; ইংরেজি casefold; যতিচিহ্ন/অতিরিক্ত
#: স্পেস ভাঙা হয়; NFKC-তে full-width/compatibility রূপ একত্রিত হয়。
_STRIP_RE = re.compile(r"[^\w\u0980-\u09FF]+", re.UNICODE)


def normalize_name(text: str) -> str:
    """নাম/প্রতিশব্দ তুলনাযোগ্য আকারে: NFKC → casefold → যতি-মুক্ত → এক-স্পেস।"""
    if not isinstance(text, str):
        return ""
    folded = unicodedata.normalize("NFKC", text).casefold().strip()
    folded = _STRIP_RE.sub(" ", folded)
    return re.sub(r"\s+", " ", folded).strip()


#: সম্পর্ক-গ্রুপ: প্রতিটি গ্রুপের সব সদস্য পরস্পরের প্রতিশব্দ।
#: বাংলা লিপির সদস্য normalize_name-এর মধ্য দিয়ে তুলনা হয় (লিপি অক্ষত)।
RELATIONSHIP_SYNONYMS: dict[str, tuple[str, ...]] = {
    "mom": ("mom", "mother", "ammu", "amu", "আম্মু", "মা", "মাম্মা", "maa", "ma"),
    "dad": ("dad", "father", "baba", "abba", "বাবা", "আব্বা", "pa", "papa"),
    "brother": ("brother", "bhai", "ভাই", "bhaia"),
    "sister": ("sister", "bon", "আপা", "apa", "বোন"),
    "wife": ("wife", "bou", "বউ", "স্ত্রী"),
    "husband": ("husband", "swami", "স্বামী", "bore"),
    "grandmother": ("grandmother", "dida", "দিদা", "nani", "নানী", "thakuma", "ঠাকুমা"),
    "grandfather": ("grandfather", "dadu", "দাদু", "nana", "নানা", "thakurda", "ঠাকুরদা"),
}

#: প্রতিলিপি-বিহীন reverse map: normalized রূপ → canonical গ্রুপ-নাম。
_ALIAS_MAP: dict[str, str] = {}
for _canon, _variants in RELATIONSHIP_SYNONYMS.items():
    _ALIAS_MAP[normalize_name(_canon)] = _canon
    for _v in _variants:
        _ALIAS_MAP.setdefault(normalize_name(_v), _canon)


def alias_group(query: str) -> str | None:
    """প্রশ্নটি কোনো সম্পর্ক-গ্রুপের সদস্য কি না — হলে canonical গ্রুপ-নাম।"""
    return _ALIAS_MAP.get(normalize_name(query))


# ---------------------------------------------------------------------------
# issue #1996 — দ্ব্যর্থকতা-ফাঁক বন্ধ + নিয়ন্ত্রণযোগ্য kill-switch
# ---------------------------------------------------------------------------

#: kill-switch env নাম: স্পষ্ট falsy মানে OFF, unset/blank = ON (default on)।
#: tri-state env contract core.feature_flags._env_flag অনুযায়ী — শুধু
#: default উল্টো (এই আচরণ owner-এর ইচ্ছাকৃত ডিজাইন, বন্ধ করা ব্যতিক্রম)।
ALIAS_AUTO_ENV = "CONTACTS_ALIAS_AUTO"
_FALSY = frozenset({"0", "false", "no", "off", "n", "f"})

#: ≤৩-অক্ষর নিয়মে না ধরা পড়া বহু-অর্থের alias টোকেন (নিচের নিয়ম দেখুন)।
AMBIGUOUS_ALIAS_TOKENS = frozenset({"bore"})


def alias_auto_enabled() -> bool:
    """Kill-switch (issue #1996-২): OFF হলে resolver কোনো মিলেই auto করবে না।

    Env-first, DB নয় — contacts ডোমেইন zero-dependency রাখতে (DRY:
    core.feature_flags-এর tri-state চুক্তি এখানে প্রতিলিপি নয়, সরল রূপ)।
    """
    raw = os.getenv(ALIAS_AUTO_ENV)
    if raw is None or raw.strip() == "":
        return True
    return raw.strip().lower() not in _FALSY


def is_ambiguous_alias_token(query: str) -> bool:
    """অস্পষ্টতা-গার্ড (issue #1996-১): alias টোকেন হলেও ছোট/বহু-অর্থ হলে অস্পষ্ট।

    নিয়ম: normalized টোকেন সম্পর্ক-গ্রুপের সদস্য এবং **canonical গ্রুপ-নাম
    নিজে নয়** এমন ছোট (≤৩ অক্ষর) variant — যেমন "pa"(dad)/"ma"(mom)/
    "maa"/"bon"/"bou"/"apa"/"amu"; অথবা ≥৪-অক্ষর কিন্তু স্পষ্ট বহু-অর্থের
    শব্দ (AMBIGUOUS_ALIAS_TOKENS, যেমন "bore")। canonical নিজেরাই ছোট হলে
    গার্ডে পড়বে না — "mom"/"dad" ইংরেজিতে অদ্বিতীয়, owner-ডিজাইনের মূল রূপ।
    সাধারণ ছোট নাম ("ali", "raj") গার্ডে পড়বে না — alias-গ্রুপের সদস্য নয়।
    """
    normalized = normalize_name(query)
    if not normalized:
        return False
    group = _ALIAS_MAP.get(normalized)
    if group is not None:
        if len(normalized) <= 3 and group != normalized:
            return True
        return normalized in AMBIGUOUS_ALIAS_TOKENS
    return normalized in AMBIGUOUS_ALIAS_TOKENS


def alias_variants(query: str) -> tuple[str, ...]:
    """প্রশ্নের জন্য যে-সব normalized রূপ কন্টাক্ট-নাম/alias-এর সাথে মেলাতে হবে।

    সাধারণ নাম হলে কেবল নিজের normalized রূপ; সম্পর্ক-শব্দ হলে গ্রুপের
    সব সদস্যের normalized রূপও যুক্ত হয় ("mom" → mom, আম্মু, মা, ammu…)।
    """
    normalized = normalize_name(query)
    if not normalized:
        return ()
    group = _ALIAS_MAP.get(normalized)
    if group is None:
        return (normalized,)
    variants = [normalized]
    for v in RELATIONSHIP_SYNONYMS[group]:
        nv = normalize_name(v)
        if nv and nv not in variants:
            variants.append(nv)
    return tuple(variants)
