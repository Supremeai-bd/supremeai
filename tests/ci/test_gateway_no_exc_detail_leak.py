"""#1840 — gateway HTTPException detail-এ exception/echo লিক গার্ড (CWE-209 মতবাদ)।

চুক্তি:
  G1 — `gateway/service/app.py`-তে `detail=str(exc...)` বা `detail=f"...{exc}..."`
       (exception-মেসেজ/ডায়নামিক echo → response-body) নতুন করে ঢুকলে টেস্ট লাল;
       `type(exc).__name__` (নাম-মাত্র, taint-free মতবাদ) অনুমোদিত।
  G2 — ফিক্সড contract বার্তাগুলোর regression anchor: config-override 400 ও
       conversation 404 চুক্তি literal থাকতে হবে; পুরনো echo literal থাকা নিষিদ্ধ।
"""

from __future__ import annotations

import re
from pathlib import Path

APP_PATH = Path(__file__).resolve().parents[2] / "apps" / "gateway" / "service" / "app.py"
# বাংলা মন্তব্য: route বডি app.py থেকে gateway/service/*_routes.py-তে সরেছে — গার্ড পুরো
# HTTP surface (app.py + route মডিউল) পড়ে; গণনা/চুক্তি একই থাকে।
ROUTE_PATHS = sorted(APP_PATH.parent.glob("*_routes.py"))


def _read_app_source() -> str:
    assert APP_PATH.exists(), f"gateway/service/app.py পাওয়া যায়নি: {APP_PATH}"
    return "\n".join(p.read_text(encoding="utf-8") for p in [APP_PATH, *ROUTE_PATHS])


def test_no_exception_message_flows_into_httpexception_detail() -> None:
    # বাংলা মন্তব্য: G1 — str(exc)/exc-interpolation detail-এ ঢুকলে CWE-209 পুনরাবৃত্তি
    source = _read_app_source()
    forbidden_patterns = (
        re.compile(r"detail\s*=\s*str\(\s*(exc|e)\b"),
        re.compile(r"detail=f\"[^\"]*\{(?:exc\}|exc\.|str\(exc)"),
    )
    for lineno, line in enumerate(source.splitlines(), start=1):
        for pattern in forbidden_patterns:
            assert pattern.search(line) is None, (
                f"app.py/*_routes.py (joined):{lineno} — exception-বার্তা detail(response-body)-এ প্রবাহ নিষিদ্ধ "
                f"(#1840 মতবাদ): {line.strip()[:160]}"
            )


def test_allowed_name_only_exc_interpolation_unchanged() -> None:
    # বাংলা মন্তব্য: নাম-মাত্র interpolation (type(exc).__name__) মতবাদ-অনুমোদিত — অক্ষত থাকবে
    source = _read_app_source()
    assert source.count("type(exc).__name__") >= 2, (
        "agent-tools/stream fail-closed হ্যান্ডলারের নাম-মাত্র interpolation অক্ষত থাকতে হবে"
    )


def test_fixed_contract_literals_present_and_echo_literals_absent() -> None:
    # বাংলা মন্তব্য: G2 — ৪টি সংশোধিত সাইটের regression anchor
    source = _read_app_source()
    assert source.count('detail="Conversation not found"') == 3, (
        "conversation 404 চুক্তি — ৩টি সাইটে ফিক্সড literal থাকতে হবে (#1840)"
    )
    assert (
        source.count('detail="Configuration key is not in the allowed dynamic override list"') == 1
    ), "dynamic-config 400 চুক্তি — ফিক্সড literal থাকতে হবে (#1840)"
    # পুরনো echo literal আর কোথাও থাকা চলবে না
    assert "is not in ALLOWED_DYNAMIC_CONFIG_KEYS\"" not in source, (
        "পুরনো key-echo literal রিগ্রেশন (#1840)"
    )
    assert re.search(r'detail=f"Conversation \{conversation_id\} not found"', source) is None, (
        "পুরনো conversation-id echo literal রিগ্রেশন (#1840)"
    )
