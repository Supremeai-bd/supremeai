"""
শেয়ার্ড HTTP ক্লায়েন্ট ইউটিলিটি — SSOT delegation layer.

Singleton-এর SSOT এখন core/http_client.py (#2719 slice-3)। এই মডিউল আর নিজের
`_shared_client` রাখে না — set/get/close compat shims সরাসরি ওই এক instance-এ
delegate করে, যাতে app-lifespan-এর ২০০-কানেকশন pool আর hot-path-এর
`get_shared_async_client()` কলাররা একই connection-pool শেয়ার করে। আগের দ্বৈত
singleton (এখানে lifespan-managed, core-তে lazy ৩০s) এখন fuse করা:

- lifespan `set_shared_client(pool)` ডাকলেই hot-path সেই pool পায় (pool-এর
  timeout 30s — core.http_client.DEFAULT_TIMEOUT-এর সাথে contract-compatible);
- shutdown `set_shared_client(None)` দিলে রেফারেন্স সাফ (pool নিজে
  service_container দিয়ে aclose হয়)।

এখানে যা রাখা হয়েছে:
- `create_async_client` — cold-path (tools/integrations) per-call lifecycle
  factory; #2719 চুক্তি অনুযায়ী এরা singleton ব্যবহার করে না (per-call proxy/
  base_url/auth ইচ্ছাকৃত)।
- `handle_api_error` — সব MCP টুল ও API ক্লায়েন্টের স্ট্যান্ডার্ড এরর-মেসেজ।
- `set_shared_client` / `get_shared_client` / `close_shared_client` —
  core.http_client-এ delegate করা compat shims (lifespan/shutdown callers;
  import surface অক্ষত)।

বাদ (zero-caller প্রমাণিত, dup-merge audit): পুরোনো module-global
`_shared_client`, `safe_fetch`, `safe_api_call` — repo-wide grep-এ কোনো caller
ছিল না।
"""

from typing import Any

import httpx

from core.http_client import (
    close_shared_async_client,
    peek_shared_async_client,
    set_shared_async_client,
)

# বাংলা মন্তব্য: Anti-Silent Hanging — cold-path factory-র default টাইমআউট।
# (SSOT singleton-এর ৩০s default core.http_client.DEFAULT_TIMEOUT-এ।)
DEFAULT_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
# বাংলা মন্তব্য: Unbounded outbound concurrency রোধে bounded connection pool।
DEFAULT_LIMITS = httpx.Limits(max_connections=100, max_keepalive_connections=20)


def set_shared_client(client: httpx.AsyncClient | None) -> None:
    """Register the application-managed client (delegates to the SSOT singleton)."""
    set_shared_async_client(client)


def get_shared_client() -> httpx.AsyncClient | None:
    """Return the shared client if one is registered (no lazy construction)."""
    return peek_shared_async_client()


async def close_shared_client() -> None:
    """Close the process-wide client during application shutdown (SSOT delegate)."""
    await close_shared_async_client()


def create_async_client(
    timeout: float | httpx.Timeout = DEFAULT_TIMEOUT,
    **kwargs: Any,
) -> httpx.AsyncClient:
    """কনফিগার করা httpx.AsyncClient তৈরি করে।

    Args:
        timeout: রিকোয়েস্ট টাইমআউট সেকেন্ডে।
        **kwargs: httpx.AsyncClient-এ পাস করার অতিরিক্ত আর্গুমেন্ট।

    Returns:
        httpx.AsyncClient ইন্সট্যান্স (context manager হিসেবে ব্যবহার করুন)।
    """
    kwargs.setdefault("limits", DEFAULT_LIMITS)
    return httpx.AsyncClient(timeout=timeout, **kwargs)


def handle_api_error(exc: Exception, status_code: int | None = None) -> str:
    """API এরর থেকে স্ট্যান্ডার্ড ইউজার-ফ্রেন্ডলি মেসেজ তৈরি করে।

    সব MCP টুল এবং API ক্লায়েন্ট থেকে এই একটি ফাংশন কল করলেই
    সামঞ্জস্যপূর্ণ এরর রেসপন্স পাওয়া যাবে।

    Args:
        exc: ক্যাচ করা এক্সেপশন।
        status_code: HTTP স্ট্যাটাস কোড (যদি থাকে)।

    Returns:
        মানবপঠনযোগ্য এরর মেসেজ স্ট্রিং।
    """
    if status_code == 401:
        return "Error: Invalid API key. Check API key or token configuration."
    if status_code == 403:
        return "Error: Permission denied. Check token permissions for this resource."
    if status_code == 404:
        return "Error: Service not found. Verify the resource name or path."
    if status_code == 429:
        return "Error: Rate limit exceeded. Please wait before retrying."
    return f"Error: API request failed - {type(exc).__name__}"
