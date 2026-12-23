"""Open threat-feed advisory layer — known malware/phishing URL membership (#1990).

বাংলা: ``core/url_policy.py`` জানে "ঠিকানায় কি ডায়াল করা যায়" (SSRF) — কিন্তু
"এই URL-টি কি জানা ম্যালওয়্যার/ফিশিং" জানত না। এই মডিউল সেই রেপিউটেশন
স্তর: URLhaus (CSV) + OpenPhish (plain list) ওপেন ফিড লাইভ ফেচ, ইন-মেমরি
TTL ক্যাশ (৬ ঘণ্টা), কোনো স্থায়ী DB নয় ("no huge database" মতবাদ)।

Placement contract (issue plan ৩): এটি **policy নয়** — ``core/url_policy.py``
ও তার ``browser/`` মিররে কোনো টেবিল যোগ হবে না (SSOT-মিরর নিয়ম অক্ষত,
``tests/test_url_policy_single_source.py`` নিরাপদ)। কল-সাইটে (web_fetch /
scraper fetch_page / integration-discovery probe) একটি advisory gate হিসেবে
বসে — প্রতিটি কল-সাইট নিজের transport shape রাখে।

Zero-account feeds — লাইসেন্স সতর্কতা (#1990): উভয় ফিড ব্যক্তিগত ব্যবহারের
জন্য উন্মুক্ত; **শুধু লোকাল মেম্বারশিপ চেকের জন্য ফেচ — কোনো পুনর্বিতরণ নয়**
(ডেটা কখনো ডিস্কে সেভ বা অন্য জায়গায় পাঠানো হয় না)।

FAIL-OPEN contract (issue plan ২ — ফিড না এলে ব্লকিং থামবে না):
  * ``is_known_threat()`` কখনো নেটওয়ার্ক চালায় না, কখনো raise করে না —
    খালি ক্যাশ = "অজানা" = False (allows);
  * ফিড অপ্রাপ্য হলে সেই সোর্সের আগের snapshot (stale) চলতে থাকে;
  * সব সোর্স ফেল করলে শুধু অজানা ধরা হয় — scraping/fetching থামে না;
  * ``refresh()``/``ensure_fresh_async()``ও কখনো raise করে না;
  * retry-storm বন্ধ: প্রতিটি সোর্সের attempt নিজের TTL-এ গেট করা (ব্যর্থ
    attempt-ও পরের retry ৬ ঘণ্টা পরেই)।

Matching contract (issue caution): **substring মিল নয়** — উভয় পক্ষ একই
normalize দিয়ে যায় (lowercase scheme/host, IDNA/punycode, trailing-dot ও
default-port ফাঁক বাদ, fragment বাদ) তারপর exact set-membership
(normalized URL সেট + normalized host সেট)।

``$0`` stealth-relay মডেলের সাথে সাংঘর্ষিক নয়: সম্পূর্ণ local set-membership,
কোনো API key নেই, কোনো পেমেন্ট নেই।
"""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import os
import threading
import time
import urllib.request
from urllib.parse import urlsplit, urlunsplit

logger = logging.getLogger(__name__)

#: Ops kill-switch (same family as SUPREMEAI_LEARNED_KNOWLEDGE): 0/false/off
#: stops all feed fetching. Already-loaded entries keep serving (lookup-only).
KILL_SWITCH = "SUPREMEAI_THREAT_FEED"

# ── feed endpoints (public, keyless) ─────────────────────────────────────────
URLHAUS_CSV_URL = "https://urlhaus.abuse.ch/downloads/csv_recent/"
OPENPHISH_FEED_URL = "https://openphish.com/feed.txt"

#: Attempt-to-attempt TTL per source (issue: "যেমন ৬ ঘণ্টা").
CACHE_TTL_SECONDS = 6 * 3600
_FETCH_TIMEOUT_SECONDS = 5.0
_USER_AGENT = "SupremeAI-ThreatFeed/1.0 (local membership check; no redistribution)"

#: Memory bounds — an in-process set, never a database ("no huge database").
URLHAUS_MAX_ENTRIES = 200_000
OPENPHISH_MAX_ENTRIES = 50_000

_DEFAULT_PORTS = {"http": "80", "https": "443"}
_SOURCES = ("urlhaus", "openphish")


def _now() -> float:
    """Seam for TTL tests (monotonic clock)."""
    return time.monotonic()


# ── state ────────────────────────────────────────────────────────────────────
_state_lock = threading.Lock()
#: per-source: entries (normalized URLs), hosts (precomputed exact-host set),
#: attempted_at (float — gates retries AND data age), error (str|None)
_state: dict[str, dict] = {
    "urlhaus": {"entries": set(), "hosts": set(), "attempted_at": 0.0, "error": None},
    "openphish": {"entries": set(), "hosts": set(), "attempted_at": 0.0, "error": None},
}


def _hosts_of(entries: set[str]) -> set[str]:
    """Exact host index (O(1) membership — never substring, never per-check split)."""
    hosts: set[str] = set()
    for entry in entries:
        host = _host_of(entry)
        if host:
            hosts.add(host)
    return hosts


def reset() -> None:
    """Clear all cached state (tests / process fresh-start). Never raises."""
    with _state_lock:
        for source in _SOURCES:
            _state[source] = {
                "entries": set(),
                "hosts": set(),
                "attempted_at": 0.0,
                "error": None,
            }


def snapshot() -> dict:
    """Read-only view for tests/telemetry: counts, ages, last errors."""
    with _state_lock:
        now = _now()
        return {
            source: {
                "entries": len(_state[source]["entries"]),
                "hosts": len(_state[source]["hosts"]),
                "age_seconds": (
                    round(now - _state[source]["attempted_at"], 3)
                    if _state[source]["attempted_at"]
                    else None
                ),
                "error": _state[source]["error"],
            }
            for source in _SOURCES
        }


# ── normalization (both sides of every comparison) ───────────────────────────
def normalize_url(url: str | None) -> str | None:
    """Canonical form for exact membership. ``None`` = unmatchable (unknown).

    lowercase scheme+host · IDNA/punycode · trailing dot stripped ·
    default port dropped · fragment dropped · empty path → "/".
    """
    try:
        raw = (url or "").strip()
        if not raw:
            return None
        parts = urlsplit(raw)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https"):
            return None
        host = parts.hostname  # lowercased, brackets/port stripped by split
        if not host:
            return None
        host = host.rstrip(".").lower()
        if not host.isascii():
            try:
                host = host.encode("idna").decode("ascii")
            except (UnicodeError, LookupError) as exc:
                logger.debug("url_threat_feed: idna encode failed for %r: %s", host, exc)
                return None  # un-encodable → unknown, fail-open
        port = parts.port  # ValueError on garbage port → caught below
        netloc = host if (port is None or str(port) == _DEFAULT_PORTS[scheme]) else f"{host}:{port}"
        path = parts.path or "/"
        return urlunsplit((scheme, netloc, path, parts.query, ""))
    except (ValueError, UnicodeError) as exc:
        logger.debug("url_threat_feed: url normalize failed: %s", exc)
        return None


def _host_of(normalized: str) -> str:
    try:
        return urlsplit(normalized).hostname or ""
    except ValueError as exc:
        logger.debug("url_threat_feed: hostname split failed: %s", exc)
        return ""


# ── feed fetching + parsing (transport-agnostic, injectable) ─────────────────
def _fetch_text(url: str) -> str:
    """One bounded HTTP GET. Raises on any failure (callers handle fail-open).

    Tests monkeypatch this seam — the live network is never required.
    """
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    # nosec B310: url is always a module-level feed constant (_FEEDS), never
    # caller- or user-supplied; bounded timeout; body decoded as text only.
    with urllib.request.urlopen(request, timeout=_FETCH_TIMEOUT_SECONDS) as response:  # nosec B310
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def _parse_urlhaus_csv(text: str) -> set[str]:
    """URLhaus CSV: ``#`` comment lines, header row, url at column index 2."""
    out: set[str] = set()
    # Strip comment lines before csv parsing (they would become junk rows).
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    reader = csv.reader(io.StringIO(body))
    for row in reader:
        if len(row) < 3 or row[0].strip().lower() == "id":
            continue
        norm = normalize_url(row[2])
        if norm:
            out.add(norm)
        if len(out) >= URLHAUS_MAX_ENTRIES:
            break
    return out


def _parse_openphish(text: str) -> set[str]:
    """OpenPhish feed.txt: one absolute URL per line, ``#`` comments allowed."""
    out: set[str] = set()
    for line in text.splitlines():
        candidate = line.strip()
        if not candidate or candidate.startswith("#"):
            continue
        norm = normalize_url(candidate)
        if norm:
            out.add(norm)
        if len(out) >= OPENPHISH_MAX_ENTRIES:
            break
    return out


_FEEDS = (
    ("urlhaus", URLHAUS_CSV_URL, _parse_urlhaus_csv),
    ("openphish", OPENPHISH_FEED_URL, _parse_openphish),
)


def refresh(*, force: bool = False) -> bool:
    """Bring each source up to date (TTL-gated per source). **Never raises.**

    Returns True when at least one source holds entries after the call
    (fresh or stale-served). A source whose fetch fails keeps its previous
    entries (stale-serving) and records the error; its next retry waits a
    full TTL so a dead feed cannot become a retry storm.
    """
    try:
        if os.getenv(KILL_SWITCH, "1").strip().lower() in {"0", "false", "off"}:
            with _state_lock:
                return any(_state[source]["entries"] for source in _SOURCES)
        now = _now()
        for source, url, parser in _FEEDS:
            with _state_lock:
                attempted_at = _state[source]["attempted_at"]
                ttl = CACHE_TTL_SECONDS
            if not force and attempted_at and (now - attempted_at) < ttl:
                continue  # fresh (or recently failed → no storm)
            try:
                entries = parser(_fetch_text(url))
            except Exception as exc:  # noqa: BLE001 — fail-open by contract
                with _state_lock:
                    _state[source]["attempted_at"] = now
                    _state[source]["error"] = f"{type(exc).__name__}: {exc}"[:200]
                logger.warning(
                    f"[threat_feed] {source} refresh failed (stale-serving, fail-open): {exc}"
                )
                continue
            with _state_lock:
                _state[source]["entries"] = entries
                _state[source]["hosts"] = _hosts_of(entries)
                _state[source]["attempted_at"] = now
                _state[source]["error"] = None
            logger.info(f"[threat_feed] {source} refreshed: {len(entries)} entries")
        with _state_lock:
            return any(_state[source]["entries"] for source in _SOURCES)
    except Exception as exc:  # noqa: BLE001 — contract: refresh never raises
        logger.warning(f"[threat_feed] refresh failed (fail-open): {exc}")
        return False


def ensure_fresh() -> bool:
    """Sync alias of :func:`refresh` (call-site vocabulary). Never raises."""
    return refresh()


async def ensure_fresh_async() -> bool:
    """Async wrapper — runs the sync refresh off the event loop. Never raises."""
    try:
        return await asyncio.to_thread(refresh)
    except Exception as exc:  # noqa: BLE001 — fail-open by contract
        logger.warning(f"[threat_feed] async refresh failed (fail-open): {exc}")
        return False


def is_known_threat(url: str | None) -> bool:
    """True only when a loaded feed already lists this exact URL or host.

    Pure cache lookup: no network, no refresh, never raises. Empty/stale
    cache → False ("অজানা" — fail-open, scraping continues).
    """
    try:
        norm = normalize_url(url)
        if not norm:
            return False
        host = _host_of(norm)
        with _state_lock:
            for source in _SOURCES:
                # Exact normalized-URL membership…
                if norm in _state[source]["entries"]:
                    return True
                # …or exact-host membership (known-bad host refused whole;
                # precomputed set — never substring, never per-check split).
                if host and host in _state[source]["hosts"]:
                    return True
        return False
    except Exception:  # noqa: BLE001 — advisory: never break the caller
        logger.debug("[threat_feed] membership check failed (fail-open)", exc_info=True)
        return False


def check_known_threat_safe(url: str) -> bool:
    """Refresh feed (TTL-gated) and check URL membership; fail-open on error."""
    try:
        ensure_fresh()
        return bool(is_known_threat(url))
    except Exception:  # noqa: BLE001 — advisory layer must never break fetch
        logger.debug("check_known_threat_safe: advisory check suppressed", exc_info=True)
        return False
