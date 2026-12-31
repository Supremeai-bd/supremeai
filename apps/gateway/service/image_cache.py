"""Prompt→image response cache (gateway sibling module, stdlib-only)।

বাংলা (adoption Part 6): একই prompt+model+n বারবার এলে HF Inference call আবার
করার মানে quota ও latency দুটোই নষ্ট। এই bounded LRU cache সফল generation-এর
b64 payload ধরে রাখে; ব্যর্থতা কখনো cache হয় না (503 আবার cache হলে সত্যিকার
ব্যর্থতা চিরস্থায়ী হতো)। Gateway image নিজে core import করে না — তাই এই module-ও
সম্পূর্ণ standalone, `image_generation.py` শুধু sibling হিসেবে import করে।

Cache flag-gated: `SUPREMEAI_IMAGE_CACHE_ENABLED` (default OFF) — OFF থাকলে
আচরণ হুবহু আগের মতো; ON করলে একই prompt-এর পুনরাবৃত্তিতে cached ছবি ফেরত যায়
(stochastic fresh variation-এর বদলে determinism — caller-এর সচেতন পছন্দ)।
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import OrderedDict
from collections.abc import Mapping

DEFAULT_MAX_ENTRIES = 64


def cache_enabled(env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get("SUPREMEAI_IMAGE_CACHE_ENABLED") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def cache_key(prompt: str, model: str, count: int) -> str:
    """(prompt, model, count) → স্থিতিশীল sha256 key।"""
    # বাংলা মন্তব্য (#3223 / upstream UB-125): unescaped `|` ডেলিমিটার-কলিশন বন্ধ —
    # আগে cache_key("2|x","a",1) == cache_key("x","a|1",2) হত; JSON-canonical
    # এনকোডিং করা মাত্র সীমানা-অসংশ্লিষ্ট।
    material = json.dumps([model, count, prompt], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class PromptImageCache:
    """Bounded LRU: key → tuple[b64_json, ...] (এক request-এর সব ছবি)।"""

    def __init__(self, max_entries: int = DEFAULT_MAX_ENTRIES) -> None:
        self._max_entries = max(1, int(max_entries))
        self._store: OrderedDict[str, tuple[str, ...]] = OrderedDict()
        self._hits = 0
        self._misses = 0

    def get(self, key: str) -> tuple[str, ...] | None:
        value = self._store.pop(key, None)
        if value is None:
            self._misses += 1
            return None
        self._store[key] = value  # LRU: সম্প্রতি ব্যবহৃত শেষে সরানো
        self._hits += 1
        return value

    def put(self, key: str, value: tuple[str, ...]) -> None:
        if not value:
            return  # খালি/ব্যর্থ generation cache নয়
        self._store.pop(key, None)
        self._store[key] = value
        while len(self._store) > self._max_entries:
            self._store.popitem(last=False)

    def clear(self) -> None:
        self._store.clear()
        self._hits = 0
        self._misses = 0

    def stats(self) -> dict[str, int]:
        return {
            "hits": self._hits,
            "misses": self._misses,
            "size": len(self._store),
            "max_entries": self._max_entries,
        }
