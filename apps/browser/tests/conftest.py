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

# বাংলা মন্তব্য (2026-12-31, মিলিত-স্যুট মডিউল-দূষণ ফিক্স): রিপোতে তিনটি main.py আছে
# (apps/core, apps/browser, apps/gateway) আর gateway-র conftest নিজের ডিরেক্টরিগুলো
# sys.path-এর শীর্ষে বসায় — ফলে একই pytest প্রসেসে browser-টেস্টের খালি `import main`
# অ্যাম্বিগুয়াস হয়ে ভুল (gateway/core) main তুলে আনত (লাইভ রসিদ: Core CI Runner-এর
# মিলিত battery-তে test_relay_entrypoint-এর ৬টি ব্যর্থতা — '/mcp/...' রুটগুলোই প্রমাণ)।
# কোনো অন্য স্যুট খালি-নামে main ইমপোর্ট করে না, তাই conftest-পর্যায়ে নির্দিষ্ট-ফাইল
# প্রিলোডই সব browser-টেস্টের জন্য deterministic সমাধান।
import importlib.util

if 'main' not in sys.modules:
    _main_spec = importlib.util.spec_from_file_location('main', _br / 'main.py')
    _main_mod = importlib.util.module_from_spec(_main_spec)
    sys.modules['main'] = _main_mod
    _main_spec.loader.exec_module(_main_mod)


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
