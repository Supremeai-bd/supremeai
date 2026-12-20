"""Retry/degrade wrapper for ``SupabaseDB`` public methods.

Split verbatim out of ``supabase_client.py`` (line-budget hotspot); the names stay
re-exported there. NOTE: ``_apply_retries_to_public_methods`` only walks a class's
own ``vars()`` — every mixin that ``SupabaseDB`` inherits must be decorated itself,
otherwise its methods silently lose this wrapper.
"""

import functools
import inspect
from collections.abc import Callable

from core.monitoring.logging_config import logger
from core.resilience.retry_handler import retry_handler


def _supabase_retry_decorator(func: Callable) -> Callable:
    """Retry sync and async Supabase operations without blocking async workers."""

    if inspect.iscoroutinefunction(func):

        @functools.wraps(func)
        async def async_wrapper(self, *args, **kwargs):
            has_any_client = bool(self.client) or bool(getattr(self, "service_client", None))
            if not has_any_client and func.__name__ not in (
                "__init__",
                "_derive_supabase_url",
                "bootstrap_schema",
                "get_bootstrap_statements",
                "_is_schema_cache_error",
                "_execute_response_with_retry",
            ):
                return None
            # বাংলা মন্তব্য: (#2226 C3 wave-1) হাতে-লেখা ৩-চেষ্টার লুপ → SSOT
            # retry_handler (max_retries=2 → মোট ৩ চেষ্টা, delay 1s→2s = আগের 2**attempt)।
            # শেষ ব্যর্থতায় নাম-ভিত্তিক fallback (get_→None, is_→False) অক্ষত।
            @retry_handler(max_retries=2, delay=1.0, backoff=2.0, use_jitter=False)
            async def _attempt():
                return await func(self, *args, **kwargs)

            try:
                return await _attempt()
            except Exception as error:
                logger.warning(
                    f"Supabase operation '{func.__name__}' failed after 3 retries: {error}"
                )
                if func.__name__.startswith("get_"):
                    return None
                if func.__name__.startswith("is_"):
                    return False
                return None

        return async_wrapper

    @functools.wraps(func)
    def wrapper(self, *args, **kwargs):
        # বাংলা মন্তব্য: কিছু মেথড (যেমন evolution_logs সংক্রান্ত) শুধুমাত্র service_client
        # ব্যবহার করে, self.client না থাকলেও সেগুলো চালানো উচিত — তাই উভয় ক্লায়েন্ট চেক করা হচ্ছে।
        has_any_client = bool(self.client) or bool(getattr(self, "service_client", None))
        if not has_any_client and func.__name__ not in (
            "__init__",
            "_derive_supabase_url",
            "bootstrap_schema",
            "get_bootstrap_statements",
            "_is_schema_cache_error",
            "_execute_response_with_retry",
        ):
            # বাংলা: আগে এখানে "None if ... else None" ছিল — দুই branch-ই None রিটার্ন করত,
            return None

        # বাংলা মন্তব্য: (#2226 C3 wave-1) হাতে-লেখা লুপ → SSOT retry_handler —
        # মোট ৩ চেষ্টা, delay 1s→2s; sync path-এ retry_handler নিজেই event-loop
        # ধরা থাকলে to_thread-পথ, না থাকলে time.sleep — আগের executor-dance-এর
        # সমতুল্য কিন্তু SSOT। শেষ ব্যর্থতায় নাম-ভিত্তিক fallback অক্ষত।
        @retry_handler(max_retries=2, delay=1.0, backoff=2.0, use_jitter=False)
        def _attempt():
            return func(self, *args, **kwargs)

        try:
            return _attempt()
        except Exception as e:
            logger.warning(
                f"Supabase operation '{func.__name__}' failed after 3 retries: {e}"
            )
            if func.__name__.startswith("get_"):
                return None
            if func.__name__.startswith("is_"):
                return False
            return None

    return wrapper


# Phase 0: control-plane writers must NOT go through the retry wrapper — it
# swallows the final exception and returns None, which turned every failed
# config write into a silent "success" (and would blindly re-run a
# version-checked write). They raise typed core.services.config_errors instead.
_CONTROL_PLANE_WRITERS = frozenset({"set_config", "set_feature_flag"})


def _apply_retries_to_public_methods(cls):
    for attr_name, attr_value in vars(cls).items():
        # বাংলা মন্তব্য: static/class method-এ instance retry wrapper বসালে descriptor
        # binding নষ্ট হয়ে self অতিরিক্ত argument হয়; এগুলো Supabase operation নয়।
        if isinstance(attr_value, (staticmethod, classmethod)):
            continue
        if (
            callable(attr_value)
            and not attr_name.startswith("_")
            and attr_name not in ("get_bootstrap_statements", "bootstrap_schema")
            and attr_name not in _CONTROL_PLANE_WRITERS
        ):
            setattr(cls, attr_name, _supabase_retry_decorator(attr_value))
    return cls
