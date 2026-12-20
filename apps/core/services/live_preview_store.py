"""Live Preview store — short-lived, capability-token previews.

বাংলা মন্তব্য
==============
প্রিভিউ HTML টেক্সট কয়েকশো KB হতে পারে; তাই প্রতিটি আর্টিফ্যাক্ট DB-তে না
রেখে process-मेमोরি-তে একটি bounded LRU-তে রাখা হয়:

* ``POST /api/v1/preview`` → build + store, ফেরে ``preview_id`` (opaque,
  128-bit random) এবং studio/raw URL;
* ``GET  /api/v1/preview/p/{id}`` → public capability URL (iframe-এ auth
  হেডার দেওয়া যায় না, তাই token-ই সক্ষমতা) — TTL + ``no-store``;
* ``GET  /api/v1/preview`` (auth) → নিজের প্রিভিউ-список; ``DELETE`` → মুছে ফেলা।

Tradeoff (honest): process restart-এ প্রিভিউ হারায় — কোড/ফাইল সবসময় source
of truth (artifact/চ্যাট), প্রিভিউ সেটারই ephemeral render। এতে memory bound
থাকে (LOW_MEMORY_MODE/512MB) এবং Redis quota পুড়ে না।
"""

from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from core.monitoring.logging_config import logger

# ── সীমা ────────────────────────────────────────────────────────────────
MAX_ENTRIES = 150
DEFAULT_TTL_SECONDS = 6 * 60 * 60  # 6h — একই প্রিভিউ বারবার খোলা যাবে, তারপর GC
MAX_HTML_BYTES = 3 * 1024 * 1024
MAX_ENTRIES_PER_OWNER = 25
# 512MB instance-এ মেমরি ফুরিয়ে যাওয়া রোধে সামগ্রিক সীমা (LRU evict)
MAX_TOTAL_BYTES = 48 * 1024 * 1024
MAX_SOURCE_BYTES = 300 * 1024  # studio-এ দেখানোর জন্য রাখা source


@dataclass
class PreviewEntry:
    preview_id: str
    title: str
    html: str
    files: list[str]
    external_deps: list[str]
    warnings: list[str] = field(default_factory=list)
    owner: str | None = None
    sources: dict[str, str] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    hits: int = 0

    @property
    def size(self) -> int:
        return len(self.html.encode("utf-8")) + sum(
            len(v.encode("utf-8")) for v in self.sources.values()
        )

    def meta(self) -> dict[str, Any]:
        return {
            "preview_id": self.preview_id,
            "title": self.title,
            "files": self.files,
            "external_deps": self.external_deps,
            "warnings": self.warnings,
            "bytes": self.size,
            "created_at": self.created_at,
            "expires_at": self.created_at + _ttl_seconds(),
            "hits": self.hits,
        }


class LivePreviewStore:
    """Thread-safe bounded LRU keyed by opaque capability id."""

    def __init__(self, max_entries: int = MAX_ENTRIES) -> None:
        self._entries: OrderedDict[str, PreviewEntry] = OrderedDict()
        self._lock = threading.Lock()
        self._max = max_entries

    # ── internal ───────────────────────────────────────────────────────
    def _gc_expired_locked(self) -> int:
        now = time.time()
        ttl = _ttl_seconds()
        stale = [k for k, e in self._entries.items() if now - e.created_at > ttl]
        for key in stale:
            self._entries.pop(key, None)
        return len(stale)

    # ── public API ─────────────────────────────────────────────────────
    def put(
        self,
        *,
        title: str,
        html: str,
        files: list[str],
        external_deps: list[str],
        warnings: list[str] | None,
        owner: str | None,
        sources: dict[str, str] | None = None,
    ) -> PreviewEntry:
        if len(html.encode("utf-8")) > MAX_HTML_BYTES:
            raise ValueError("Preview bundle too large to store.")
        entry = PreviewEntry(
            preview_id=secrets.token_urlsafe(24),
            title=title[:120] or "Live Preview",
            html=html,
            files=files,
            external_deps=external_deps,
            warnings=list(warnings or []),
            owner=owner,
            sources=_cap_sources(sources),
        )
        with self._lock:
            self._gc_expired_locked()
            if owner:
                owned = [k for k, e in self._entries.items() if e.owner == owner]
                while len(owned) >= MAX_ENTRIES_PER_OWNER:
                    self._entries.pop(owned.pop(0), None)
            self._entries[entry.preview_id] = entry
            self._entries.move_to_end(entry.preview_id)
            while len(self._entries) > self._max or self._total_bytes() > MAX_TOTAL_BYTES:
                if len(self._entries) <= 1:
                    break
                evicted, _ = self._entries.popitem(last=False)
                logger.debug("Live preview evicted (LRU): %s", evicted)
        return entry

    def _total_bytes(self) -> int:
        return sum(e.size for e in self._entries.values())

    def get(self, preview_id: str, *, count_hit: bool = False) -> PreviewEntry | None:
        with self._lock:
            self._gc_expired_locked()
            entry = self._entries.get(preview_id)
            if entry is None:
                return None
            if count_hit:
                entry.hits += 1
                self._entries.move_to_end(preview_id)
            return entry

    def delete(self, preview_id: str, *, owner: str | None = None) -> bool:
        with self._lock:
            entry = self._entries.get(preview_id)
            if entry is None:
                return False
            if owner is not None and entry.owner != owner:
                return False
            self._entries.pop(preview_id, None)
            return True

    def list_for(self, owner: str) -> list[dict[str, Any]]:
        with self._lock:
            self._gc_expired_locked()
            return [
                e.meta()
                for e in sorted(self._entries.values(), key=lambda x: x.created_at, reverse=True)
                if e.owner == owner
            ]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            self._gc_expired_locked()
            return {
                "entries": len(self._entries),
                "max_entries": self._max,
                "bytes": sum(e.size for e in self._entries.values()),
                "ttl_seconds": _ttl_seconds(),
            }

    def clear(self) -> None:  # testing helper
        with self._lock:
            self._entries.clear()


def _cap_sources(sources: dict[str, str] | None) -> dict[str, str]:
    if not sources:
        return {}
    out: dict[str, str] = {}
    total = 0
    for path, text in sources.items():
        if not isinstance(text, str):
            continue
        blob = len(text.encode("utf-8"))
        if total + blob > MAX_SOURCE_BYTES:
            break
        out[path] = text
        total += blob
    return out


def _ttl_seconds() -> int:
    import os

    try:
        return int(os.getenv("LIVE_PREVIEW_TTL_SECONDS", str(DEFAULT_TTL_SECONDS)))
    except ValueError:
        return DEFAULT_TTL_SECONDS


live_preview_store = LivePreviewStore()

__all__ = ["LivePreviewStore", "PreviewEntry", "live_preview_store"]
