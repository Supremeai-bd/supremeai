# backend/core/intelligent_silent_catcher.py
# বাংলা মন্তব্য: গ্লোবাল এক্সেপশন ও থ্রেড ক্র্যাশ ক্যাচার। রানটাইমে হওয়া যেকোনো সাইলেন্ট বা আনহ্যান্ডেলড
# ক্র্যাশ সনাক্ত করে তা Intelligent Error Bus-এ পাঠিয়ে দেওয়া হয়।

import sys
import threading
import traceback

from core.errors.error_bus import with_error_bus
from core.messaging.event_bus import ErrorContext, ErrorEvent, error_event_bus
from core.monitoring.logging_config import logger

# বাংলা (adoption Part 6): Sentry transaction tracing 100% (`traces_sample_rate=1.0`)
# free/paid tier-এ সবচেয়ে বড় silent খরচ — error capture (`capture_exception`)
# sample rate দিয়ে প্রভাবিত হয় না, তাই tracing 10%-এ নামানোয় কোনো error হারায় না।
# `SUPREMEAI_SENTRY_TRACES_SAMPLE_RATE` দিয়ে ফেরত বাড়ানো যায় (0..1, অকার্যকর মান = 0.1)।
DEFAULT_TRACES_SAMPLE_RATE = 0.1


def resolve_traces_sample_rate(raw: object) -> float:
    """Sentry trace sample rate resolve — অবৈধ/missing হলে নিরাপদ 0.1, clamp [0, 1]।"""
    try:
        value = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_TRACES_SAMPLE_RATE
    if value != value or value in (float("inf"), float("-inf")):  # NaN/inf guard
        return DEFAULT_TRACES_SAMPLE_RATE
    return max(0.0, min(1.0, value))


@with_error_bus("handle_unhandled_exception")
def handle_unhandled_exception(exc_type, exc_value, exc_tb):
    """Custom sys.excepthook to catch silent/unhandled crashes globally.

    বাংলা মন্তব্য: রানটাইমে কোনো আনহ্যান্ডেলড এক্সেপশন বা থ্রেড ক্র্যাশ হলে এটি কল হবে এবং এরর বাসে ইভেন্ট এমিট করবে।
    """
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_tb)
        return

    error_msg = f"UNHANDLED_RUNTIME_EXCEPTION: {exc_value}"
    tb_str = "".join(traceback.format_tb(exc_tb))

    logger.error("{}", error_msg)

    # Try to find the originating module
    module = "intelligent_silent_catcher"
    if exc_tb:
        frame = exc_tb
        while frame.tb_next:
            frame = frame.tb_next
        module = frame.tb_frame.f_globals.get("__name__", "intelligent_silent_catcher")

    # Emit to Intelligent Error Bus
    error_event_bus.emit(
        ErrorEvent(
            module=module,
            error_type="SILENT_RUNTIME_CRASH_DETECTED",
            message=error_msg,
            severity="CRITICAL",
            structured_context=ErrorContext(module=module, env="production"),
            context={"traceback": tb_str, "exception_type": str(exc_type)},
        )
    )

    # 🚀 Send to Sentry Error Bus
    try:
        import os

        import sentry_sdk

        dsn = os.getenv("SENTRY_DSN")
        if dsn:
            if not sentry_sdk.Hub.current.client:
                sentry_sdk.init(
                    dsn=dsn,
                    traces_sample_rate=resolve_traces_sample_rate(
                        os.getenv("SUPREMEAI_SENTRY_TRACES_SAMPLE_RATE")
                    ),
                )
            sentry_sdk.capture_exception(exc_value)
    except Exception as e:
        logger.debug(f"⚠️ Sentry SDK integration failed: {e}")

    # Call the original excepthook to preserve default behavior (like printing to stderr)
    sys.__excepthook__(exc_type, exc_value, exc_tb)


def thread_target_wrapper(target):
    """Wrapper to catch silent thread crashes.

    বাংলা মন্তব্য: থ্রেডের ভেতরের সাইলেন্ট ক্র্যাশ ক্যাচ করার জন্য থ্রেড টার্গেটের চারপাশে একটি ট্রাই-ক্যাচ র্যাপার।
    """

    def wrapper(*args, **kwargs):
        try:
            return target(*args, **kwargs)
        except Exception as e:
            handle_unhandled_exception(type(e), e, e.__traceback__)

    return wrapper


def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
    """Python 3.8+ stdlib thread excepthook for unhandled thread exceptions."""
    if args.exc_type in (SystemExit, KeyboardInterrupt):
        return
    handle_unhandled_exception(args.exc_type, args.exc_value, args.exc_traceback)


def install_excepthook():
    """Install the custom exception hook to catch all unhandled exceptions without side effects."""
    sys.excepthook = handle_unhandled_exception
    # Python 3.8+ stdlib API — cleanly intercepts uncaught thread exceptions
    threading.excepthook = _thread_excepthook
    logger.info("🛡️ Intelligent Silent Catcher hooks installed via stdlib excepthooks.")


# Alias for backward-compatibility
setup_silent_catcher = install_excepthook
