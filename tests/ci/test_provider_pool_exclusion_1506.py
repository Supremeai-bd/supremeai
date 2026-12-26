"""tests/ci/test_provider_pool_exclusion_1506.py — পুল-এক্সক্লুশন সোর্স-কনট্র্যাক্ট (#1506 A2)।

provider pool দুই জায়গায় wildcard (`^PREFIX(?:_.*)?$`) দিয়ে কি খোঁজে —
gateway/provider_chain.py ও gateway/service/pool.py। দুটোই অবশ্যই
gateway/service/adaptive_routing.is_shared_pool_key_env ফিল্টারের মাধ্যমে
``*_MONITOR`` (যেমন GROQ_API_KEY_DEPLOYMENT_MONITOR) কে সাধারণ chat pool থেকে
বাদ দেবে — নইলে ডেডিকেটেড মনিটর-কি ইউজার-ট্রাফিকের RPM/TPD কোটা ভাগ করে ফেলে।
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AR_PATH = ROOT / "apps" / "gateway" / "service" / "adaptive_routing.py"


def _load_adaptive_routing():
    spec = importlib.util.spec_from_file_location("adaptive_routing_1506", AR_PATH)
    m = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("adaptive_routing_1506", m)
    spec.loader.exec_module(m)
    return m


def test_deployment_monitor_key_excluded_from_pool():
    """GROQ_API_KEY_DEPLOYMENT_MONITOR পুলে যায় না — ডেডিকেটেড মনিটর-কি সংরক্ষিত।"""
    ar = _load_adaptive_routing()
    assert ar.is_shared_pool_key_env("GROQ_API_KEY_DEPLOYMENT_MONITOR") is False


def test_regular_suffix_key_still_in_pool():
    """সাধারণ সাফিক্স কি (GROQ_API_KEY_2) আজও পুলে — এক্সক্লুশন অতি-আগ্রাসী নয়।"""
    ar = _load_adaptive_routing()
    assert ar.is_shared_pool_key_env("GROQ_API_KEY_2") is True


def test_both_scan_sites_use_the_pool_filter():
    """সোর্স-কনট্র্যাক্ট: দুই স্ক্যান-সাইটই adaptive_routing এর ফিল্টার ইমপোর্ট/ব্যবহার করে।"""
    chain_src = (ROOT / "apps" / "gateway" / "provider_chain.py").read_text(encoding="utf-8")
    pool_src = (ROOT / "apps" / "gateway" / "service" / "pool.py").read_text(encoding="utf-8")
    assert "is_shared_pool_key_env" in chain_src, "provider_chain.py স্ক্যানে পুল-ফিল্টার হারিয়ে গেছে"
    assert "is_shared_pool_key_env" in pool_src, "pool.py স্ক্যানে পুল-ফিল্টার হারিয়ে গেছে"
    ar_src = AR_PATH.read_text(encoding="utf-8")
    assert '"_MONITOR"' in ar_src or "'_MONITOR'" in ar_src, (
        "DEDICATED_KEY_ENV_SUFFIXES থেকে _MONITOR সরে গেলে মনিটর-কি পুলে ঢুকে যাবে"
    )
