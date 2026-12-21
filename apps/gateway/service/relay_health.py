"""relay_health.py — negative-result cache for the stealth webhook relay.

বাংলা: STEALTH_WEBHOOK রিলে যদি 404/5xx দেয় বা টাইমআউট হয়, প্রতিটি রিকোয়েস্ট
তার পুরো RTT ব্যয় করে শুধু "এখনো মৃত" শিখতে — তারপর fail over করে। 2026-12-21
লাইভ অডিটে দেখা গেছে deployed worker-এ chat route 404 — প্রতিটি chat রিকোয়েস্ট
সেই RTT আগে দিচ্ছিল। এই মডিউল সেই শিক্ষা TTL-ক্যাশে রাখে:

- `note_relay_failure(url, status, reason)` → ব্যর্থতা রেকর্ড; threshold ছুঁলে
  cooldown শুরু। 404 (route missing) হলে সাথে সাথে — এটি deterministic
  misconfiguration, flap নয়।
- `is_relay_down(url)` → cooldown চলাকালীন True; caller সাথে সাথে সৎ
  transport-failure ফেরত দিয়ে পরের provider-এ যেতে পারে (শূন্য RTT ব্যয়)।
- `note_relay_success(url)` → অবস্থা মুছে ফেলে; পরের রিকোয়েস্ট আবার রিলে ব্যবহার করবে।
- `purge()` → admin endpoint (POST /admin/relay/refresh) half-open probe সাথে
  চালানোর জন্য।

প্রকৃতি: pure stdlib, monotonic clock injectable, কোনো I/O নেই — unit-testable
এবং হট পাথে O(1)। Fail-open: এই মডিউলের কোনো ব্যতিক্রম কখনো রিকোয়েস্ট ভাঙে না।
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

logger = logging.getLogger("supremeai.relay_health")

# বাংলা: cooldown ডিফল্ট 120s — যথেষ্ট দ্রুত (মৃত রিলে ২ মিনিটে আবার probe হয়),
# আবার flap নয়। Env দিয়ে ops ঠিক করতে পারে।
_COOLDOWN_ENV = "SUPREMEAI_RELAY_COOLDOWN_S"
_DEFAULT_COOLDOWN_S = 120.0

# বাংলা: 404 = route missing — deterministic ভুল, একবারেই cooldown।
# বাকি (5xx/timeout/connect) দুবার পরপর হলে cooldown — এক-এর ঝাপসা ব্যর্থতা
# একটি সুস্থ রিলেকে চিহ্নিত করতে পারত।
_IMMEDIATE_STATUSES = frozenset({404})
_CONSECUTIVE_THRESHOLD_DEFAULT = 2

# হট পাথে O(1) রাখতে ছোট বাউন্ড — কনফিগারযোগ্য রিলে সংখ্যা বাস্তবে অল্প।
_MAX_ENTRIES = 64

# বাংলা: consecutive failure গোনার জানালা — এর বাইরে পুরোনো ব্যর্থতা ভুলে যাই।
_FAILURE_WINDOW_S = 90.0

_STATE: Dict[str, Dict[str, Any]] = {}


def _cooldown_s() -> float:
    raw = os.getenv(_COOLDOWN_ENV, "").strip()
    try:
        value = float(raw) if raw else _DEFAULT_COOLDOWN_S
        return value if value > 0 else _DEFAULT_COOLDOWN_S
    except (TypeError, ValueError):
        return _DEFAULT_COOLDOWN_S


def _threshold() -> int:
    raw = os.getenv("SUPREMEAI_RELAY_FAILURE_THRESHOLD", "").strip()
    try:
        value = int(raw) if raw else _CONSECUTIVE_THRESHOLD_DEFAULT
        return value if value >= 1 else _CONSECUTIVE_THRESHOLD_DEFAULT
    except (TypeError, ValueError):
        return _CONSECUTIVE_THRESHOLD_DEFAULT


def relay_key(url: str) -> str:
    """Stable cache key: scheme+host+port+path of the normalized target."""
    try:
        parts = urlsplit(url if "://" in url else "http://" + url)
        host = (parts.hostname or "").lower()
        if not host:
            return ""
        port = parts.port or (443 if parts.scheme == "https" else 80)
        return f"{parts.scheme}://{host}:{port}{parts.path or '/'}"
    except (ValueError, AttributeError):
        return ""


def mask_host(url: str) -> str:
    """Host-only view, safe for admin payloads (no path/query/userinfo echo)."""
    try:
        parts = urlsplit(url if "://" in url else "http://" + url)
        host = (parts.hostname or "").lower()
        return host or "(unparseable-host)"
    except (ValueError, AttributeError):
        return "(unparseable-host)"


def _entry(key: str) -> Dict[str, Any]:
    entry = _STATE.get(key)
    if entry is None:
        if len(_STATE) >= _MAX_ENTRIES:
            # বাংলা: সবচেয়ে পুরোনো এন্ট্রি বাদ — বাউন্ড ছোট, O(n) এখানে সস্তা।
            oldest = min(_STATE, key=lambda k: _STATE[k].get("last_seen", 0.0))
            _STATE.pop(oldest, None)
        entry = {
            "failures": 0,
            "last_status": 0,
            "last_reason": "",
            "last_failure_at": 0.0,
            "down_until": 0.0,
            "total_failures": 0,
            "total_successes": 0,
            "last_seen": 0.0,
        }
        _STATE[key] = entry
    return entry


def note_relay_failure(url: str, status: int = 0, reason: str = "") -> None:
    """Record a relay failure; opens cooldown on threshold (404 opens instantly)."""
    try:
        key = relay_key(url)
        if not key:
            return
        now = time.monotonic()
        entry = _entry(key)
        entry["last_seen"] = now
        entry["last_status"] = int(status or 0)
        entry["last_reason"] = str(reason or "")[:60]
        # বাংলা: জানালার বাইরের পুরোনো ব্যর্থতা রিসেট — streak শুধু সাম্প্রতিক ব্যর্থতা।
        if entry["failures"] and now - entry["last_failure_at"] > _FAILURE_WINDOW_S:
            entry["failures"] = 0
        entry["failures"] += 1
        entry["last_failure_at"] = now
        entry["total_failures"] += 1
        opens_now = int(status or 0) in _IMMEDIATE_STATUSES or entry["failures"] >= _threshold()
        if opens_now:
            entry["down_until"] = now + _cooldown_s()
            logger.warning(
                "relay_health: relay %s quarantined for %.0fs (status=%s reason=%s consecutive=%s)",
                mask_host(url),
                _cooldown_s(),
                entry["last_status"],
                entry["last_reason"],
                entry["failures"],
            )
    except Exception as exc:  # noqa: BLE001 — health tracking must never break a request
        logger.debug("relay_health.note_relay_failure ignored (%s)", type(exc).__name__)


def note_relay_success(url: str) -> None:
    """A healthy round-trip clears the relay's quarantine immediately."""
    try:
        key = relay_key(url)
        if not key:
            return
        entry = _entry(key)
        now = time.monotonic()
        entry["last_seen"] = now
        entry["failures"] = 0
        entry["down_until"] = 0.0
        entry["total_successes"] += 1
    except Exception as exc:  # noqa: BLE001
        logger.debug("relay_health.note_relay_success ignored (%s)", type(exc).__name__)


def is_relay_down(url: str, now: Optional[float] = None) -> bool:
    """True only inside an open cooldown window (zero-cost hot-path check)."""
    try:
        key = relay_key(url)
        if not key:
            return False
        entry = _STATE.get(key)
        if entry is None:
            return False
        current = time.monotonic() if now is None else now
        return current < entry["down_until"]
    except Exception:  # noqa: BLE001 — fail-open: tracking must never block a request
        return False


def relay_state(url: str) -> Dict[str, Any]:
    """Inspect one relay (admin surface); masked host, never the raw URL."""
    key = relay_key(url)
    entry = _STATE.get(key) if key else None
    now = time.monotonic()
    if entry is None:
        return {"relay": mask_host(url), "state": "unknown", "down_remaining_s": 0.0}
    remaining = max(0.0, entry["down_until"] - now)
    return {
        "relay": mask_host(url),
        "state": "down" if remaining > 0 else "healthy",
        "down_remaining_s": round(remaining, 1),
        "consecutive_failures": entry["failures"],
        "last_status": entry["last_status"],
        "last_reason": entry["last_reason"],
        "total_failures": entry["total_failures"],
        "total_successes": entry["total_successes"],
    }


def snapshot() -> List[Dict[str, Any]]:
    """All tracked relays for the admin dashboard (hosts masked)."""
    return [relay_state(key) for key in sorted(_STATE)]


def purge() -> int:
    """Admin refresh: forget every quarantine so the next request probes live."""
    count = sum(1 for entry in _STATE.values() if entry["down_until"] > 0)
    _STATE.clear()
    return count


def reset_for_tests() -> None:
    """Test isolation hook — clears state and is not used by production code."""
    _STATE.clear()
