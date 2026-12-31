"""gateway/service/ttl_cache.py - Shared in-process TTL cache primitives.

Deep audit 2026-11-28 (D-fix): ``web_grounding`` and ``url_open`` shipped
byte-identical ``_cache_get``/``_cache_put`` implementations, which the
anti-duplication guard correctly flagged. The two fetchers keep their own
module-level ``_cache`` dicts and TTL constants (tests introspect them); only
the algorithm lives here now.
"""
from __future__ import annotations

import threading
import time
from typing import Any

Store = dict[str, tuple[float, Any]]


def cache_get(store: Store, lock: threading.Lock, ttl_seconds: float, key: str) -> Any | None:
    with lock:
        hit = store.get(key)
        if not hit:
            return None
        stored_at, value = hit
        if time.time() - stored_at > ttl_seconds:
            store.pop(key, None)
            return None
        return value


def cache_put(store: Store, lock: threading.Lock, max_entries: int, key: str, value: Any | None) -> None:
    with lock:
        # বাংলা মন্তব্য (#3223 / upstream UB-125): দুটি রুট-ফিক্স —
        # (১) max_entries <= 0 = আনবাউন্ডেড (খালি store-এ min() → ValueError ক্র্যাশ নয়);
        # (২) বিদ্যমান কী রিফ্রেশ করলে তার স্লট পাওয়াই আছে — ভুলে অন্য পুরোনো কী ইভিক্ট নয়।
        if key not in store and max_entries > 0 and len(store) >= max_entries:
            oldest = min(store, key=lambda k: store[k][0])
            store.pop(oldest, None)
        store[key] = (time.time(), value)
