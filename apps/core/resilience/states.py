"""Circuit-breaker state vocabulary — canonical enum (#1969 cycle break).

আগে ``CircuitBreakerState`` ``circuit_breaker.py``-তে ছিল, তাই
``optimized_redis_client → circuit_breaker → config_service →
optimized_redis_client`` import SCC-তে একটি কড়া ছিল। নিউট্রাল
মডিউলে সরানোর পর স্টেট-ব্যবহারকারী মডিউল (redis client ইত্যাদি)
সরাসরি এখান থেকে import করে — breaker implementation-এর উপর
নির্ভরতা থাকে না। ``circuit_breaker`` নামটি re-export রাখে
(পুরনো importer/টেস্ট অক্ষত)।
"""

from __future__ import annotations

from enum import StrEnum


class CircuitBreakerState(StrEnum):
    """Circuit breaker states.

    Issue #684 (H-05): this enum is the CANONICAL breaker-state vocabulary.
    Other breaker implementations historically spelled the same states as
    "open"/"closed"/"half_open" (core.circuit_breaker.CircuitState — whose
    lowercase values are persisted to Redis and exposed via API payloads),
    "HALF-OPEN" with a hyphen (predictive breaker), or raw string literals
    (auto-healer, redis client, chaos worker). Do NOT introduce new state
    literals: reuse these members, and route any externally-produced state
    string through normalize_circuit_state() before comparing.
    """

    CLOSED = "CLOSED"  # Normal operation — requests pass through
    OPEN = "OPEN"  # Failing — requests are rejected immediately
    HALF_OPEN = "HALF_OPEN"  # Testing — limited requests allowed
