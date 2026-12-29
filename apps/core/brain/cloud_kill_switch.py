"""Cloud-mesh kill-switch store — persistent per-node / global kill flags.

বাংলা: আগে ``api/routes/cloud_mesh.py``-এর kill-switch ছিল খালি stub —
শুধু log করে ``{"status": "success"}`` ফেরত দিত, কোনো node-এর traffic
সত্যিই বন্ধ করত না (২০২৬-১২-২৯ full audit, ক্যাটাগরি ১৬, P0)। এই মডিউল
সেই ফাঁকটা বন্ধ করে: kill flag লেখা হয় একটা shared store-এ, আর
``ParallelCloudRouter`` (provider বাছাইয়ের সময়) ও core chat entry
(``stream_chat_sse``) দুটোই এই store চেক করে।

Persistence-এর স্তর (ParallelCloudRouter-এর status প্যাটার্নের মতোই):
  1. Upstash Redis REST configured থাকলে সেখানে (key-তে কোনো TTL নেই —
     kill flag ইচ্ছে করে মুছে না দেওয়া পর্যন্ত থেকে যায়)।
  2. না থাকলে ``settings.redis_url`` / ``upstash_redis_url``-এর sync Redis।
  3. কোনোটাই না থাকলে in-process dict (single-instance deployment-এর জন্য;
     restart-এ হারিয়ে যাবে — response-এ ``persisted`` ফিল্ডে সেটা সৎভাবে
     জানানো হয়)।

এছাড়া deploy-time env seed আছে: ``SUPREMEAI_KILLED_NODES`` (comma-সেপারেটেড,
``*`` মানে global)। Env দিয়ে পিন করা node API restore দিয়ে ওঠানো যায়
না — সেটা ইচ্ছাকৃত: env হলো সবচেয়ে শক্তিশালী, restart-proof kill।

Fail behavior: store backend error দিলে check fail-open হয় (local cache +
env seed যা বলে সেটাই), কিন্তু warning log হয়। অর্থাৎ Redis outage-এ
পুরো chat বন্ধ হয়ে না গিয়ে kill-search স্থানীয় অবস্থানে নেমে আসে —
availability-র জন্য এই tradeoff ইচ্ছাকৃত ও এখানে লিখে রাখা হলো।
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any

from core.config import settings
from core.messaging.upstash_redis_queue import UpstashRedisQueue
from core.monitoring.logging_config import logger

GLOBAL_NODE = "__global__"
_GLOBAL_ALIASES = {"*", "all", "global", GLOBAL_NODE}
_KILL_PREFIX = "cloud_mesh:kill:"
_INDEX_KEY = "cloud_mesh:kill:index"
_DEFCON_KEY = "cloud_mesh:defcon"

_lock = threading.Lock()
_local_killed: set[str] = set()
_local_defcon: int | None = None

_upstash: UpstashRedisQueue | None = None
_redis_client: Any | None = None
_redis_tried = False


def normalize_node(node: str | None) -> str:
    """Node নাম normalize করে: strip/lower; global alias হলে sentinel।"""
    cleaned = (node or "").strip().lower()
    if cleaned in _GLOBAL_ALIASES:
        return GLOBAL_NODE
    return cleaned


def env_killed_nodes() -> set[str]:
    """``SUPREMEAI_KILLED_NODES`` env seed — deploy-time persistent kill।"""
    raw = os.getenv("SUPREMEAI_KILLED_NODES", "") or ""
    return {normalize_node(part) for part in raw.split(",") if part.strip()}


def _get_upstash() -> UpstashRedisQueue:
    global _upstash
    if _upstash is None:
        _upstash = UpstashRedisQueue(timeout=2.0)
    return _upstash


def _get_redis() -> Any | None:
    """Sync Redis client (lazy, ছোট timeout সহ)। না থাকলে None।"""
    global _redis_client, _redis_tried
    if _redis_tried:
        return _redis_client
    _redis_tried = True
    url = getattr(settings, "redis_url", None) or getattr(
        settings, "upstash_redis_url", None
    )
    if not url:
        return None
    try:
        import redis

        _redis_client = redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
        )
    except Exception as exc:  # pragma: no cover - env-dependent
        logger.warning("cloud kill-switch: Redis client বানানো যায়নি: %s", exc)
        _redis_client = None
    return _redis_client


def _backend_get(key: str) -> str | None:
    upstash = _get_upstash()
    if upstash.configured:
        val = upstash.get(key)
        return None if val is None else str(val)
    client = _get_redis()
    if client is not None:
        val = client.get(key)
        return None if val is None else str(val)
    return None


_KILL_SWITCH_TTL_SECONDS = 86400 * 30  # 30d bounded persistence for Redis TTL policy


def _backend_set(key: str, value: str) -> bool:
    """Backend-এ লেখে (৩০ দিনের bounded TTL সহ)। কোনো backend না থাকলে False।"""
    upstash = _get_upstash()
    if upstash.configured:
        return bool(upstash.set(key, value))
    client = _get_redis()
    if client is not None:
        client.set(key, value, ex=_KILL_SWITCH_TTL_SECONDS)
        return True
    return False


def _backend_delete(key: str) -> bool:
    upstash = _get_upstash()
    if upstash.configured:
        # Upstash queue-এ delete wrapper নেই; "0" লিখলেই reader-এর কাছে মৃত।
        return bool(upstash.set(key, "0"))
    client = _get_redis()
    if client is not None:
        client.delete(key)
        return True
    return False


def backend_persistent() -> bool:
    """কোনো shared backend (Upstash/Redis) configured কি না।"""
    if _get_upstash().configured:
        return True
    return _get_redis() is not None


def _read_index() -> set[str]:
    try:
        raw = _backend_get(_INDEX_KEY)
    except Exception as exc:  # pragma: no cover - env-dependent
        logger.warning("cloud kill-switch: index পড়া যায়নি: %s", exc)
        return set()
    if not raw:
        return set()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return {normalize_node(str(item)) for item in parsed if str(item).strip()}
    except (ValueError, TypeError):
        logger.warning("cloud kill-switch: index JSON ভাঙা — উপেক্ষা করা হলো")
    return set()


def _write_index(nodes: set[str]) -> None:
    try:
        _backend_set(_INDEX_KEY, json.dumps(sorted(nodes)))
    except Exception as exc:  # pragma: no cover - env-dependent
        logger.warning("cloud kill-switch: index লেখা যায়নি: %s", exc)


def is_killed(node: str | None) -> bool:
    """এই node (বা global) kill করা হয়েছে কি না।

    Global kill যেকোনো node-এর জন্য True দেয়। Env seed API দিয়ে
    ওঠানো যায় না, তাই env-পিন করা node এখানে সবসময় True।
    """
    cleaned = normalize_node(node)
    env = env_killed_nodes()
    if GLOBAL_NODE in env or cleaned in env:
        return True
    with _lock:
        if GLOBAL_NODE in _local_killed or cleaned in _local_killed:
            return True
    # Backend চেক: local-এ নেই মানেই backend-এ নেই এমন নয় (অন্য instance লিখেছে)।
    try:
        for candidate in {GLOBAL_NODE, cleaned}:
            if _backend_get(f"{_KILL_PREFIX}{candidate}") == "1":
                with _lock:
                    _local_killed.add(candidate)
                return True
    except Exception as exc:  # pragma: no cover - env-dependent
        logger.warning("cloud kill-switch: backend পড়া যায়নি, local state ব্যবহার: %s", exc)
    return False


def is_global_killed() -> bool:
    return is_killed(GLOBAL_NODE)


def list_killed() -> list[str]:
    """Store-এ বর্তমানে kill করা সব node (env seed সহ)।"""
    nodes = env_killed_nodes()
    with _lock:
        nodes |= set(_local_killed)
    nodes |= _read_index()
    return sorted(nodes)


def set_killed(node: str | None, reason: str = "") -> dict[str, Any]:
    """Node kill করে। Global alias (``*``/``all``) দিলে পুরো mesh বন্ধ।"""
    cleaned = normalize_node(node)
    if not cleaned:
        raise ValueError("target_node খালি — kill করার মতো node নেই")
    with _lock:
        _local_killed.add(cleaned)
        known = set(_local_killed) | _read_index()
    persisted = False
    try:
        persisted = _backend_set(f"{_KILL_PREFIX}{cleaned}", "1")
        if persisted:
            _write_index(known)
    except Exception as exc:  # pragma: no cover - env-dependent
        logger.warning("cloud kill-switch: backend লেখা যায়নি: %s", exc)
    if reason:
        logger.critical("KILL SWITCH চালু node=%s কারণ=%s", cleaned, reason)
    return {
        "node": cleaned,
        "killed": True,
        "global_killed": is_global_killed(),
        "persisted": persisted,
        "effective_weight": 0.0,
    }


def clear_killed(node: str | None) -> dict[str, Any]:
    """Node restore করে (kill flag সরায়)। Env-পিন করা node env থাকলে
    killed-ই থেকে যাবে — response-এ ``env_pinned`` দিয়ে সেটা জানানো হয়।"""
    cleaned = normalize_node(node)
    with _lock:
        _local_killed.discard(cleaned)
        known = (set(_local_killed) | _read_index()) - {cleaned}
    persisted = False
    try:
        persisted = _backend_delete(f"{_KILL_PREFIX}{cleaned}")
        if persisted:
            _write_index(known)
    except Exception as exc:  # pragma: no cover - env-dependent
        logger.warning("cloud kill-switch: backend থেকে মোছা যায়নি: %s", exc)
    env_pinned = cleaned in env_killed_nodes() or GLOBAL_NODE in env_killed_nodes()
    return {
        "node": cleaned,
        "killed": is_killed(cleaned),
        "env_pinned": env_pinned,
        "persisted": persisted,
    }


def set_defcon(level: int) -> dict[str, Any]:
    """DEFCON level (1–5) store করে। Level 1 = maintenance mode —
    chat entry সেটা দেখে 503 দেয় (cloud_mesh docstring-এর পুরনো দাবি,
    এবার সত্যিই enforce হয়)।"""
    global _local_defcon
    lvl = int(level)
    if lvl < 1 or lvl > 5:
        raise ValueError("DEFCON level 1–5 এর মধ্যে হতে হবে")
    with _lock:
        _local_defcon = lvl
    persisted = False
    try:
        persisted = _backend_set(_DEFCON_KEY, str(lvl))
    except Exception as exc:  # pragma: no cover - env-dependent
        logger.warning("cloud kill-switch: DEFCON লেখা যায়নি: %s", exc)
    return {"defcon_level": lvl, "maintenance_mode": lvl == 1, "persisted": persisted}


def get_defcon() -> int | None:
    global _local_defcon
    with _lock:
        local = _local_defcon
    if local is not None:
        return local
    try:
        raw = _backend_get(_DEFCON_KEY)
        if raw:
            _local_defcon = int(raw)
            return _local_defcon
    except Exception as exc:  # pragma: no cover - env-dependent
        logger.warning("cloud kill-switch: DEFCON পড়া যায়নি: %s", exc)
    return None


def maintenance_mode() -> bool:
    """DEFCON 1 চালু থাকলে True — chat entry এই অবস্থায় 503 দেবে।"""
    return get_defcon() == 1


def _reset_in_memory_for_tests() -> None:
    """Test-only: in-process state মোছে (backend-এ হাত দেয় না)।"""
    global _local_defcon
    with _lock:
        _local_killed.clear()
        _local_defcon = None
