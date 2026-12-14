"""core.rate_limiting — rate-limiter পরিবারের শেয়ার্ড বিশুদ্ধ কোর (#2226 C7 L1).

বাংলা মন্তব্য: ৮টি limiter class-এর মধ্যে যে algorithm-অংশগুলো হুবহু এক (in-memory
sliding-window hit-tracking, daily fallback counter, bounded fallback cache) আগে
প্রতিটি ফাইলে কপি করা ছিল — এখানে একবার লেখা। public class-গুলো (AsyncRateLimiter,
InMemoryFallbackLimiter, DailyQuotaLimiter, TenantRateLimiter, IntelligentRateLimiter,
SlidingWindowRateLimiter, GlobalRateLimiterMiddleware, RateLimitMiddleware) তাদের
আগের import path ও API নিয়ে অক্ষুণ্ণ — শুধু ভেতরের যুক্তি এখান থেকে নেয়।

সক্রিয় অ্যাপ-লেভেল লিমিটার: `core.rate_limit.RateLimitMiddleware`
(core.app_builder.create_app থেকে; core.app:app = canonical prod app)।
`core.api.middleware.GlobalRateLimiterMiddleware` legacy test-app (core.api.server:app)-এ।
"""

from core.rate_limiting.window import (
    SLIDING_WINDOW_LUA,
    DailyCounter,
    SlidingWindowHits,
    make_bounded_cache,
)

__all__ = [
    "SLIDING_WINDOW_LUA",
    "DailyCounter",
    "SlidingWindowHits",
    "make_bounded_cache",
]
