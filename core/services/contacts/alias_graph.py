"""core/services/contacts/alias_graph.py — Deterministic relationship-alias graph.

বাংলা (T1): "mom"-এর মতো সম্পর্ক-শব্দকে ইউজারের ভাষার বিকল্প রূপে মেলানোর
নিয়ম-ভিত্তিক গ্রাফ — LLM-এর হাতে নয় (প্ল্যান ধাপ ২: Relationship Alias Mapping)।
প্রতিটি গ্রুপ = এক সম্পর্কের সব পরিচিত রূপ (EN + Banglish + বাংলা লিপি)।

চুক্তি: শুধু pure function — কোনো I/O, কোনো LLM, কোনো randomness।
"""
from __future__ import annotations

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
