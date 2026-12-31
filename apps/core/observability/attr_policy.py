"""core/observability/attr_policy.py — span-attribute policy স্তর (issue #1012).

তিনটি ঘোষিত নীতি (policy):
- ``genai``   — strict ৮-attribute GenAI semconv allowlist (genai_attrs.py-তেই, অক্ষুণ্ণ);
- ``generic`` — key-ভিত্তিক denylist + value-ভিত্তিক নিয়ম (default, সাধারণ trace_span);
- ``http``    — safe HTTP key রাখে; URL-জাতীয় (query-সহ) key সবসময় drop।

# বাংলা মন্তব্য: মূল নীতি (issue #1012) — কোনো attribute চুপচাপ ড্রপ হতে পারবে না:
# প্রতিটি রিটার্নে ড্রপ হওয়া key-এর তালিকা (dropped_keys) বহন করা হয় এবং
# ড্রপের প্রতিটি ঘটনায় key-এর নাম (মান কখনো নয়) রেট-লিমিটেড debug লগে যায়।

semconv/leak সীমানা: prompt/response/secret-জাতীয় key, nested container, None,
secret-আকৃতির মান (``sk-…``, ``Bearer …``, JWT) এবং query-string-সহ URL কোনো
পথে (trace_span / set_attribute / raw span / auto-instrumentation) exported
span বা event-এ পৌঁছায় না — export-time sanitizer (telemetry.py) সব পথ ছেঁকে।
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable

PolicyResult = tuple[dict[str, Any], tuple[str, ...]]

_logger = logging.getLogger(__name__)

# বাংলা মন্তব্য: ড্রপ-লগ প্লাবন ঠেকাতে একই key-এর লগ lru_cache-এ রেট-লিমিট হয়।
import functools


@functools.lru_cache(maxsize=64)
def _log_dropped_key(policy: str, key: str) -> None:
    # বাংলা: শুধু key-এর নাম লগ হয় — value কখনোই নয় (leak-প্রতিরোধ)।
    _logger.debug("telemetry attr policy [%s] dropped key: %s", policy, key)


# বাংলা মন্তব্য: generic denylist — সীমানা-সহ regex (সেগমেন্ট-মিল), যাতে
# "context" "content"-কে ধরে না আর "trending_count" "token"-কে ধরে না।
_GENERIC_DENYLIST_RE = re.compile(
    r"(?i)(?:^|[^a-z0-9])"
    r"(prompt|response|messages|content|api_?key|apikey|token|secret|authorization|"
    r"cookie|password|credential|passwd|bearer|auth|session_id|ssn|card_number)"
    r"(?:[^a-z0-9]|$)"
)

# বাংলা মন্তব্য: HTTP-নির্দিষ্ট অসুরক্ষিত key — URL/query সর্বদা drop (query-তে secret থাকতে পারে)。
_HTTP_DROP_RE = re.compile(r"(?i)(?:^|[^a-z0-9])(url|uri|query|target|referer)(?:[^a-z0-9]|$)")

# বাংলা মন্তব্য: value-আকৃতি সীমানা — API-key প্রিফিক্স, Bearer টোকেন, JWT তিন-অংশ।
_SECRET_VALUE_RE = re.compile(
    r"(?i)^sk-|^rk-|^Bearer\s+|^Basic\s+|^ey[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$"
)

# বাংলা মন্তব্য: string-মানের দৈর্ঘ্য-সীমা — বড় text (prompt/error message) span-এ যায় না।
_STRING_VALUE_CAP = 200

_PRIMITIVE_TYPES = (bool, int, float, str)


def _allowed_generic_value(value: Any) -> bool:
    # বাংলা: nested/None মান drop (সেখানে prompt/secret লুকিয়ে থাকে)।
    if value is None or isinstance(value, (dict, set)):
        return False
    if isinstance(value, str):
        return len(value) <= _STRING_VALUE_CAP
    if isinstance(value, _PRIMITIVE_TYPES):
        return True
    if isinstance(value, (list, tuple)):
        # বাংলা: সমসত্ত্ব primitive সিকোয়েন্স পাস; string সদস্যেরও সীমা।
        return all(
            (len(item) <= _STRING_VALUE_CAP) if isinstance(item, str) else isinstance(item, _PRIMITIVE_TYPES)
            for item in value
        )
    return False


def _sanitize_generic(
    attributes: dict[str, Any] | None,
    extra_key_drop: Callable[[str], bool] | None = None,
) -> PolicyResult:
    """Generic পলিসি: denylist key + unsafe value ছেঁকে (clean, dropped_keys) দেয়।

    # বাংলা: URL-জাতীয় key (query-string সহ) generic পলিসিতেই সর্বদা ড্রপ —
    # যাতে raw span / auto-instrumentation পথেও query secret বাদ যায় (issue #1012 AC2)।
    """
    if not attributes:
        return {}, ()
    clean: dict[str, Any] = {}
    dropped: list[str] = []
    for key, value in attributes.items():
        if not isinstance(key, str):
            # বাংলা: non-string key OTel attribute-এ বৈধ নয় — drop।
            dropped.append(str(key))
            continue
        if (
            _GENERIC_DENYLIST_RE.search(key)
            or _HTTP_DROP_RE.search(key)
            or (extra_key_drop is not None and extra_key_drop(key))
        ):
            _log_dropped_key("generic", key)
            dropped.append(key)
            continue
        if isinstance(value, str) and _SECRET_VALUE_RE.match(value):
            _log_dropped_key("generic", key)
            dropped.append(key)
            continue
        if not _allowed_generic_value(value):
            _log_dropped_key("generic", key)
            dropped.append(key)
            continue
        clean[key] = tuple(value) if isinstance(value, list) else value
    return clean, tuple(dropped)


def sanitize_generic(attributes: dict[str, Any] | None) -> PolicyResult:
    """সাধারণ (generic) পলিসি — trace_span ও set_attribute পথের ডিফল্ট।"""
    return _sanitize_generic(attributes)


def sanitize_http(attributes: dict[str, Any] | None) -> PolicyResult:
    """HTTP পলিসি: safe HTTP key রাখে; URL/query-জাতীয় key সর্বদা drop।"""
    return _sanitize_generic(
        attributes,
        extra_key_drop=lambda key: bool(_HTTP_DROP_RE.search(key)),
    )


def sanitize_genai(attributes: dict[str, Any] | None) -> PolicyResult:
    """GenAI পলিসি — strict ৮-attribute allowlist (genai_attrs.py এক্সপোর্ট)।

    # বাংলা: mapping layer অক্ষুণ্ণ রাখতে genai_attrs এখানেই রি-এক্সপোর্ট করা হয়।
    """
    # বাংলা (#3244): flat `core.` নেমস্পেস — ডকার-ইমেজে `apps` প্যাকেজ নেই।
    from core.observability.genai_attrs import (
        GENAI_ALLOWED_KEYS,
        GENAI_ATTR_MAP,
        map_genai_attributes,
    )

    clean = map_genai_attributes(attributes)
    source = attributes or {}
    # বাংলা: ম্যাপিং-বহির্ভূত key-গুলো ঘোষিতভাবে গণনা করা হয় (friendly ও canonical রূপে)।
    dropped = tuple(
        str(key) for key in source if not isinstance(key, str) or GENAI_ATTR_MAP.get(key, key) not in GENAI_ALLOWED_KEYS
    )
    return clean, dropped


POLICIES: dict[str, Callable[[dict[str, Any] | None], PolicyResult]] = {
    "generic": sanitize_generic,
    "http": sanitize_http,
    "genai": sanitize_genai,
}


def apply_policy(policy: str, attributes: dict[str, Any] | None) -> PolicyResult:
    """ঘোষিত পলিসি অনুযায়ী (clean, dropped_keys) রিটার্ন; অজানা পলিসি generic-এ পতিত হয়।

    # বাংলা: অজানা পলিসি-নাম কখনো fail-open নয় — সবচেয়ে কঠোর সাধারণ নীতিতে পতিত হয়।
    """
    handler = POLICIES.get(policy, sanitize_generic)
    return handler(attributes)
