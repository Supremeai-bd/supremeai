"""Retry/degrade wrapper for ``SupabaseDB`` public methods.

Split verbatim out of ``supabase_client.py`` (line-budget hotspot); the names stay
re-exported there. NOTE: ``_apply_retries_to_public_methods`` only walks a class's
own ``vars()`` — every mixin that ``SupabaseDB`` inherits must be decorated itself,
otherwise its methods silently lose this wrapper.
"""

import asyncio
import functools
import inspect
import time
from collections.abc import Callable

from core.monitoring.logging_config import logger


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
            for attempt in range(3):
                try:
                    return await func(self, *args, **kwargs)
                except Exception as error:
                    if attempt == 2:
                        logger.warning(
                            f"Supabase operation '{func.__name__}' failed after 3 retries: {error}"
                        )
                        if func.__name__.startswith("get_"):
                            return None
                        if func.__name__.startswith("is_"):
                            return False
                        return None
                    delay = 2**attempt
                    logger.warning(
                        f"Supabase operation '{func.__name__}' failed: {error}. Retrying in {delay}s..."
                    )
                    await asyncio.sleep(delay)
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

        max_retries = 3
        for attempt in range(max_retries):
            try:
                return func(self, *args, **kwargs)
            except Exception as e:
                # Handle schema cache error via existing logic if possible, or just retry
                if attempt < max_retries - 1:
                    sleep_time = 2**attempt
                    logger.warning(
                        f"Supabase operation '{func.__name__}' failed: {e}. Retrying in {sleep_time}s..."
                    )
                    # FIX: original used time.sleep() which blocks the entire event loop
                    # when called from an async route. Detect async context and use
                    # asyncio.sleep() instead — but we can't `await` from a sync function.
                    # Workaround: detect running event loop; if found, switch to asyncio.run
                    # of an async sleep. This is still blocking but at least yields to
                    # the OS scheduler. The CORRECT fix is to make callers wrap with
                    # asyncio.to_thread() — see ADMIN_TASKS.md for migration plan.
                    try:
                        asyncio.get_running_loop()
                        # We're inside an event loop — can't use time.sleep without blocking.
                        # Use loop.run_in_executor to push the sleep to a thread pool.
                        import concurrent.futures

                        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                            future = ex.submit(time.sleep, sleep_time)
                            future.result(timeout=sleep_time + 1)
                    except RuntimeError:
                        # No running event loop — sync context, time.sleep is fine
                        time.sleep(sleep_time)
                else:
                    logger.warning(
                        f"Supabase operation '{func.__name__}' failed after {max_retries} retries: {e}"
                    )
                    # Return safe fallbacks based on method name prefix
                    if func.__name__.startswith("get_"):
                        return None
                    if func.__name__.startswith("is_"):
                        return False
                    return None
        return None

    return wrapper


# Phase 0: control-plane writers must NOT go through the retry wrapper — it
# swallows the final exception and returns None, which turned every failed
# config write into a silent "success" (and would blindly re-run a
# version-checked write). They raise typed core.services.config_errors instead.
_CONTROL_PLANE_WRITERS = frozenset({"set_config", "set_feature_flag"})


def _apply_retries_to_public_methods(cls):
    for attr_name, attr_value in vars(cls).items():
        if (
            callable(attr_value)
            and not attr_name.startswith("_")
            and attr_name not in ("get_bootstrap_statements", "bootstrap_schema")
            and attr_name not in _CONTROL_PLANE_WRITERS
        ):
            setattr(cls, attr_name, _supabase_retry_decorator(attr_value))
    return cls
