"""core/ flat-structure ratchet (#1052 steps 1 + 5): the core/*.py root only shrinks and stays mapped.

বাংলা মন্তব্য: core/-এর রুটে ১৬১টি .py ফাইল সমতলভাবে পড়ে আছে। বড় রিফ্যাক্টর (ফাইল সরানো) ঝুঁকিপূর্ণ,
তাই আগে শূন্য-ঝুঁকির দুই ধাপ:
  • ধাপ ১ — core/README.md-এর "Module map"-এ প্রতিটি রুট-মডিউল সাব-সিস্টেম অনুযায়ী তালিকাভুক্ত।
  • ধাপ ৫ — র‍্যাচেট: রুট-ফাইল সংখ্যা কখনো বাড়বে না; কমলে CEILING-ও নামাতে হবে (stale নয়)।
নতুন কোড core/<subsystem>/ সাব-প্যাকেজে যাবে — রুটে নয়।
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "apps" / "core"  # বাংলা: reorg-পরবর্তী SSOT — `core/` রুট থেকে `apps/core/`-এ
README = CORE / "README.md"
MAP_HEADING = "## Module map"

# বাংলা: ২০২৬-১২-০৭ reconciliation — main-এ root ১৬১-এ বেড়েছিল কিন্তু ceiling
# stale (১৫৭) থেকে গিয়েছিল; বাস্তবতার সাথে re-anchor করা হলো, এখান থেকে আবার
# শুধু নামবে — কোনো ফাইল সরালে/মুছলে এই সংখ্যাও কমান।
# ১৬১ → ১৬২ (#1883): নতুন সাব-সিস্টেম নয় — ৩,৩৪২-লাইনের config_classification.py
# ভেঙে config_specs_data.py (টেবিল) আলাদা হয়েছে; পাথটা test_config_specs_data_split.py
# আর তিনটি CI loader-এ pin করা। core/config/ প্যাকেজে সরালে এটা আবার ১৬১ করুন।
# ১৬২ → ১৬১ (#2149): competitive_kit.py root থেকে সরে গেছে (kit module split);
# core/README.md map থেকেও সরানো হয়েছে — প্রতিটি রুট-মডিউল ঠিক একবার map-এ।
# ১৬১ → ১৫৮ (#2199, R1-b প্রথম batch): retry_handler.py, retry_budget.py,
# reliability_controller.py root থেকে সরে core/resilience/ প্যাকেজে গেছে
# (import-path একই commit-এ ঠিক করা; পুরোনো path আর import হয় না)।
# ১৫৮ → ১৫৫ (#2199, R1-b batch 2): enum_guard → core/security/,
# rate_limit_quota → core/limits/ (নতুন, ইচ্ছাকৃত), state_machine → core/agents/।
# ১৫৮ → ১৫৬ (#2199, R1-b batch 2): rate_limit_quota → core/limits/,
# state_machine → core/orchestration/। `enum_guard.py` রুটেই রাখা হয়েছে —
# `core/security/` tiny_brain_pr_guard-এ SECRET_PREFIX (মানুষ-রিভিউয়ের দরজা);
# একটা নাম-পরিবর্তনমাত্র সরানোর জন্য সেই বাজেট খরচ করা ঠিক নয়। সতর্কতা: এই সংখ্যা `core/*.py`
# **সব** ফাইল গোনে (155), আর module_layout_guard-এর flat সংখ্যা `__init__`/`conftest`
# বাদ দেয় (153)। একই শব্দ "flat", দুই measure — গুলিয়ে ফেলা যাবে না (মাপা ভুলে
# একবার 153 বসানো হয়েছিল, test_core_root_never_grows তা ধরেছে)।
# ১৪০ → ১৩৭ (apps/ reorg reconciliation): mcp_allowlist/mcp_audit/mcp_client/
# mcp_policy/mcp_policy_schema_generated → core/mcp_runtime/, worker_service →
# core/execution/, execution_adapters → core/execution/; নতুন রুট মডিউল
# capability_seam, context_compaction, loop_guard, skill_catalog map-এ যোগ
# (আগে কোডে ছিল, map-এ নয় — ratchet-ই ধরেছে)। CEILING চলমান গণনায় re-anchor।
# ১৩৭ → ১৩৬ (#3079 D2): admin_god.py hard-cut (ডিলিট) — কিন্তু README map ও
# CEILING আপডেট হয়নি (test_ceiling_is_tight/test_ratchet_is_not_vacuous ধরেছে,
# Refs #2918 ধাপ ২)। map থেকে stale `admin_god.py` সরানো হয়েছে; CEILING
# চলমান গণনায় (১৩৬) re-anchor — এখান থেকে আবার শুধু নামবে।
CEILING = 133  # ১৩৬ → ১৩৩ (#3311 C.1): _monitoring_legacy/health_check/logging_config hard-cut


def _root_modules() -> set[str]:
    return {path.name for path in CORE.glob("*.py") if path.is_file()}


def _mapped_modules() -> list[str]:
    text = README.read_text(encoding="utf-8")
    assert MAP_HEADING in text, "core/README.md-এ 'Module map' সেকশন নেই"
    section = text.split(MAP_HEADING, 1)[1]
    return re.findall(r"`([A-Za-z0-9_]+\.py)`", section)


def test_core_root_never_grows() -> None:
    count = len(_root_modules())
    assert count <= CEILING, (
        f"core/-এর রুটে {count}টি .py (সীমা {CEILING}) — নতুন মডিউল core/<subsystem>/ সাব-প্যাকেজে রাখুন (#1052)"
    )


def test_ceiling_is_tight() -> None:
    count = len(_root_modules())
    assert count >= CEILING, (
        f"রুট-মডিউল {count}-এ নেমেছে — tests/ci/test_core_flat_ratchet.py-এর CEILING {CEILING} → {count} করুন"
        " এবং core/README.md map থেকে মুছে যাওয়া ফাইল সরান"
    )


def test_every_root_module_is_mapped_exactly_once() -> None:
    mapped = _mapped_modules()
    root = _root_modules()
    dupes = sorted({name for name in mapped if mapped.count(name) > 1})
    missing = sorted(root - set(mapped))
    stale = sorted(set(mapped) - root)
    assert not dupes, f"map-এ একাধিকবার: {dupes}"
    assert not missing, f"core/README.md Module map-এ নেই: {missing}"
    assert not stale, f"map-এ আছে কিন্তু core/-এ নেই (সরান): {stale}"


def test_ratchet_is_not_vacuous() -> None:
    # বাংলা: glob ভুল পাথে চললে ০ ফাইল → সবুজ; তা ঠেকাতে পরিচিত মডিউল থাকা বাধ্যতামূলক।
    root = _root_modules()
    # বাংলা (#2199): নমুনা তিনটি long-lived রুট-মডিউল — `state_machine.py` আর রুটে নেই
    # (batch 2-এ core/agents/-এ), তাই নমুনাও বাস্তবতার সাথে বদলেছে; নিয়ম শিথিল নয়।
    assert {"config.py", "main.py", "db.py"} <= root
    assert len(_mapped_modules()) == len(root)
