import sys
from pathlib import Path

_br = Path(__file__).resolve().parent.parent
if str(_br) not in sys.path:
    sys.path.insert(0, str(_br))
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Self-alias so \browser.* imports resolve to satellite root
import types

if 'browser' not in sys.modules:
    browser_mod = types.ModuleType('browser')
    browser_mod.__path__ = [str(REPO_ROOT)]
    sys.modules['browser'] = browser_mod


import pytest


@pytest.fixture(autouse=True)
def _reset_relay_surface_state():
    """প্রতি টেস্টের আগে relay-এর in-memory surface-অবস্থা পরিষ্কার।

    surface_controls (S1 concurrency/S2 affinity/S6 cache/S8 quality)
    request-path-এ সংযুক্ত হওয়ার পর cache/affinity/kill-switch অবস্থা
    মডিউল-গ্লোবাল। টেস্টগুলো শেয়ার্ড prompt ব্যবহার করে, তাই per-test
    reset না হলে এক টেস্টের ক্যাশ পরের টেস্টের সিদ্ধান্ত বদলে দেয়।
    """
    try:
        import server as relay_server
    except Exception:  # pragma: no cover - কনফিগ-স্বাধীন টেস্টগুলোর জন্য
        yield
        return
    relay_server._answer_cache = relay_server.TenantSemanticCache(sliding_refresh=True)
    relay_server._session_affinity = relay_server.TenantSessionAffinity()
    relay_server._concurrency_limiter = relay_server.EngineConcurrencyLimiter()
    relay_server._single_flight = relay_server.SingleFlight()
    relay_server._engine_latency = {"duck": 500.0, "gemini": 1500.0}
    relay_server._engine_disabled = {}
    relay_server._session_state = {}
    relay_server._engine_health = relay_server.EngineHealthTracker()
    # gemini pooled clients — এক টেস্টের পুল পরের টেস্টের লুপে টেনে যেতে পারে।
    try:
        gem_mod = sys.modules.get(relay_server.GeminiCookieEngine.__module__)
        if gem_mod is not None and hasattr(gem_mod, "_POOLED_CLIENTS"):
            gem_mod._POOLED_CLIENTS.clear()
    except Exception:  # pragma: no cover
        pass
    yield
