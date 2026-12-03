"""tests/ci/test_provider_pool_exclusion_1506.py — monitor-key pool exclusion (#1506 A2).

`GROQ_API_KEY_DEPLOYMENT_MONITOR` ডেডিকেটেড মনিটর-কি — chat user-traffic pool-এ
সোষিত হলে একই RPM/TPD প্রতিযোগিতা করে। provider_chain.py-র suffix-scan এখন এটি
বাদ দেয় (অন্যান্য `_MODEL/_BASE_URL/_URL`-এর সাথে)।
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHAIN = ROOT / "gateway" / "provider_chain.py"


def test_pool_scan_excludes_deployment_monitor_suffix():
    src = CHAIN.read_text(encoding="utf-8")
    assert '"_DEPLOYMENT_MONITOR"' in src, "monitor-key exclusion সরিয়ে ফেলা হলে সোষণ ফিরে আসবে"
    # বাদ-তালিকা suffix-endswith পথেই হতে হবে (regex-এ negative-lookahead নয়) —
    # যেন `_MODEL`-জাতীয় আগের বাদগুলোর সাথে একই প্রক্রিয়ায় চলে।
    assert 'env_k.upper().endswith(s) for s in ["_MODEL", "_BASE_URL", "_URL", "_DEPLOYMENT_MONITOR"]' in src


def test_monitor_key_still_classified_and_audited():
    """exclusion মানে key অদৃশ্য নয় — অডিট/শ্রেণিবিন্যাসে থাকে (scripts/devops/_audit.py,
    core/config_classification.py)।"""
    audit = (ROOT / "scripts" / "devops" / "_audit.py").read_text(encoding="utf-8")
    assert "GROQ_API_KEY_DEPLOYMENT_MONITOR" in audit
    cls = (ROOT / "core" / "config_classification.py").read_text(encoding="utf-8")
    assert "GROQ_API_KEY_DEPLOYMENT_MONITOR" in cls
