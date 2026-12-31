"""Sliding-window throttle for credential endpoints (login brute-force guard).

Two independent buckets are consumed per login attempt: the caller IP and the
targeted email (hashed so raw addresses are not kept as in-memory keys).
Thresholds default to 20 attempts per 60 seconds and can be tuned with env
vars ``LOGIN_RATE_WINDOW_SECONDS``, ``LOGIN_RATE_MAX_PER_IP`` and
``LOGIN_RATE_MAX_PER_EMAIL``.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from collections import deque
from typing import Tuple

logger = logging.getLogger("supremeai.gateway.auth_rate_limit")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        logger.warning("Ignoring invalid %s value", name)
        return default


_BUCKET_CAP = 10_000
_hits: dict[str, deque[float]] = {}
_lock = threading.Lock()


def _limits() -> Tuple[float, int, int]:
    """Current thresholds (read per call so deployment env changes apply live)."""
    return (
        float(_env_int("LOGIN_RATE_WINDOW_SECONDS", 60)),
        _env_int("LOGIN_RATE_MAX_PER_IP", 20),
        _env_int("LOGIN_RATE_MAX_PER_EMAIL", 20),
    )


def _consume(bucket: str, limit: int, window_s: float, now: float) -> Tuple[bool, float]:
    dq = _hits.get(bucket)
    if dq is None:
        if len(_hits) >= _BUCKET_CAP:
            for key in [k for k, v in _hits.items() if not v or v[-1] < now - window_s]:
                _hits.pop(key, None)
            while len(_hits) >= _BUCKET_CAP:
                _hits.pop(next(iter(_hits)))
        dq = _hits[bucket] = deque()
    # বাংলা মন্তব্য (#3223 / upstream UB-115খ): উইন্ডোর ঠিক সীমানায় (now - dq[0] ==
    # window_s) এন্ট্রি মেয়াদোত্তীর্ণ — স্ট্রিক্ট `<` থাকলে সেটি থেকে যেত আর ঠিক সেই
    # মুহূর্তেই retry_after=1.0s নিয়ে ব্লক হত (বাউন্ডারি ওভার-ব্লকিং)।
    while dq and dq[0] <= now - window_s:
        dq.popleft()
    if len(dq) >= limit:
        return False, max(1.0, window_s - (now - dq[0]))
    dq.append(now)
    return True, 0.0


def _email_bucket(email: str) -> str:
    digest = hashlib.sha256((email or "").strip().lower().encode("utf-8")).hexdigest()
    return "email:" + digest[:32]


def check_login_attempt(client_ip: str, email: str) -> Tuple[bool, float]:
    """Consume one attempt from both buckets; return (allowed, retry_after_s)."""
    window_s, max_per_ip, max_per_email = _limits()
    now = time.time()
    ip_key = "ip:" + (client_ip or "unknown")
    email_key = _email_bucket(email)
    with _lock:
        ip_allowed, ip_retry = _consume(ip_key, max_per_ip, window_s, now)
        if not ip_allowed:
            # বাংলা মন্তব্য (#3223 / upstream UB-115ক): IP-ব্লকড অ্যাটাকারের রিকোয়েস্ট আর
            # ভিকটিমের email-bucket খরচ করবে না — আগে নিঃশর্ত দুই-বাকেট কনজিউম করে
            # অ্যাকাউন্ট-DoS করত (IP শেষ হলে email-ও নিঃশেষ)।
            return False, ip_retry
        email_allowed, email_retry = _consume(email_key, max_per_email, window_s, now)
    if not email_allowed:
        return False, email_retry
    return True, 0.0


def reset_rate_limits() -> None:
    """Clear in-memory buckets (test helper)."""
    with _lock:
        _hits.clear()
