"""core/tests/core/test_no_sync_event_loop_dependency.py — অডিট ২০২৬-১২-০৯ (P1-২)।

বাংলা: `asyncio.get_event_loop()`-এর আচরণ ৩.১২-এ DeprecationWarning, আর ৩.১৪-তে
কড়া: **চলমান লুপ না থাকলে RuntimeError** ("There is no current event loop in
thread ...")। কোডবেসে ৫টি sync ফাংশন এটি ব্যবহার করত — এদের প্রত্যেকটি এমন পথে
চলে যেখানে লুপ থাকা বাধ্যতামূলক নয় (থ্রেড, CLI, সেলারি ওয়ার্কার, স্ক্রিপ্ট)।
আজ Python ৩.১১-তে চুপচাপ কাজ করে; ৩.১৪-এ গিয়ে ফাটবে।

এই টেস্ট **আজকের** আচরণই সত্যি করে তোলে: প্রতিটি ক্লাস/ফাংশন এমন থ্রেডে
চালানো হয় যেখানে কোনো ইভেন্ট লুপ নেই। আগের কোডে এগুলো RuntimeError দিত
(প্রমাণ ছিল বাগের রিপোর্টে), এখন চলতে হবে।
"""

from __future__ import annotations

import asyncio
import importlib
import threading

import pytest

pytestmark = pytest.mark.timeout(60)


def _in_thread_without_loop(fn):
    """নতুন থ্রেডে চালাই — সেখানে কোনো ইভেন্ট লুপ নেই (৩.১৪-এর ডিফল্ট বাস্তবতা)।"""
    result: dict[str, object] = {}

    def _run() -> None:
        # ৩.১৪-এর আচরণ নিশ্চিত করি: এই থ্রেডে লুপ নেই
        asyncio.set_event_loop(None)
        try:
            result["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 — টেস্টে ব্যর্থতা রেকর্ড করছি
            result["error"] = exc

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    thread.join(timeout=30)
    assert not thread.is_alive(), "কার্যক্রম ৩০s-এ শেষ হয়নি (সম্ভাব্য hang)"
    if "error" in result:
        raise AssertionError(f"লুপ-বিহীন থ্রেডে ব্যর্থ: {result['error']!r}") from result["error"]  # type: ignore[arg-type]
    return result["value"]


def test_sse_generator_init_needs_no_event_loop():
    """`SafeSSEGenerator.__init__` sync — আগে লুপ ছাড়া RuntimeError দিত।"""
    sse = importlib.import_module("core.api.routes.stream_chat_sse")

    generator = _in_thread_without_loop(
        lambda: sse.SafeSSEGenerator(prompt="hi", user_id="u1")
    )
    assert generator._last_heartbeat > 0


def test_redis_circuit_breaker_records_failure_without_loop():
    """সার্কিট-ব্রেকারে সময় মাপা লুপ-নিরপেক্ষ হতে হবে (আগে RuntimeError)।"""
    mod = importlib.import_module("core.optimization.optimized_redis_client")
    breaker_cls = next(
        obj for name, obj in vars(mod).items()
        if isinstance(obj, type) and "Breaker" in name and hasattr(obj, "record_failure")
    )

    def _exercise():
        breaker = breaker_cls()
        breaker.record_failure()
        return breaker.last_failure_time

    stamp = _in_thread_without_loop(_exercise)
    assert isinstance(stamp, float)
    assert stamp > 0


def test_intent_router_sync_path_without_loop_uses_regex_fallback():
    """লুপ না থাকলে `route_sync` regex-পথে সিধে ফল দেয়, RuntimeError নয়।"""
    mod = importlib.import_module("core.routing.intent_router_v2")
    router_cls = next(
        obj for name, obj in vars(mod).items()
        if isinstance(obj, type) and hasattr(obj, "route_sync")
    )
    router = router_cls()
    result = _in_thread_without_loop(lambda: router.route_sync("hello there"))
    assert result is not None


def test_service_container_lookup_without_loop_does_not_raise():
    """সার্ভিস-রেজিস্ট্রি লুকআপ sync পাথে ভাঙবে না।

    `_get_service_attr` (`core/service_container.py`) হলো আসল sync রেজলভার।
    আগে এতে `asyncio.get_event_loop()` ছিল — লুপ-বিহীন থ্রেডে RuntimeError।
    এখন `get_running_loop()`: লুপ নেই → RuntimeError ধরা পড়ে, নিরাপদ পথে যায়।
    এখানে অজানা নাম দিই, ফলে প্রত্যাশা কেবল "ব্যর্থ হলেও RuntimeError নয়"।
    """
    mod = importlib.import_module("core.service_container")
    resolver = getattr(mod, "_get_service_attr", None)
    assert callable(resolver), "sync রেজলভার _get_service_attr আর নেই — টেস্ট হালনাগাদ করুন"

    def _lookup():
        try:
            return resolver("__definitely_not_registered__")
        except (AttributeError, KeyError):
            # প্রত্যাশিত: অজানা নাম = হয়তো AttributeError, কিন্তু কখনো
            # "There is no current event loop" নয় (সেটাই P1-২-এর বাগ ছিল)।
            return None

    assert _in_thread_without_loop(_lookup) is None


def test_no_sync_function_calls_get_event_loop_in_core():
    """প্রতিরক্ষামূলক স্ক্যান: `core/`-এর কোনো **sync** ফাংশনে `get_event_loop()` না থাকুক।

    AST দিয়ে দেখি — async ফাংশনে ডাকলে সমস্যা নেই, sync-এ গেলেই ভবিষ্যৎ-বিস্ফোরণ।
    """
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[3] / "core"
    offenders: list[str] = []
    for path in root.rglob("*.py"):
        if "tests" in path.parts or "pyerrorfix" in path.parts:
            continue  # pyerrorfix-এর কাজই পুরনো প্যাটার্ন শনাক্ত করা
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if isinstance(fn, ast.AsyncFunctionDef):
                continue
            for node in ast.walk(fn):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "get_event_loop"
                ):
                    offenders.append(f"{path.relative_to(root.parent)}:{node.lineno} in {fn.name}()")
    assert not offenders, "sync ফাংশনে get_event_loop() — ৩.১৪-এ RuntimeError:\n  " + "\n  ".join(offenders)
