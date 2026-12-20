"""core/tests/memory/test_memory_ownership_1093.py — memory ownership contract (#1093).

চুক্তি (docs/architecture/MEMORY_OWNERSHIP_1093.md):
  • ssot_adapter = best-effort dual-write → `public.memories` SSOT — fail-open, never
    raises, status=candidate (HITL), PII-strip, deterministic owner_id;
  • তিন "ম্যানেজার" তিন স্তর — FreeTierMemoryManager (budget/middleware) vs
    UnifiedMemoryInterface (facade API) vs LongTermMemory (embed store) — distinct,
    merge নয়; নাম-ধাঁধা (long_term_memory.MemoryManager ≠ memory_manager.FreeTierMemoryManager)
    পিন করা যেন ভুল-রিফ্যাক্টর ধরা পড়ে;
  • context_tiers = designed-not-wired (roadmap L0/L1/L2 spec) — zero-prod-import
    অবস্থাটি দৃশ্যমান থাকবে (wiring আলাদা acceptance);
  • মূল wiring pins — বদলালে ownership doc আপডেট বাধ্যতামূলক।
"""

from __future__ import annotations

import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.memory import ssot_adapter as ssa
from core.memory.context_tiers import TierLevel
from core.memory.long_term_memory import MemoryManager as LTMemoryManager
from core.memory_manager import FreeTierMemoryManager, get_memory_manager
from core.knowledge.unified_memory import UnifiedMemoryInterface

REPO_ROOT = Path(__file__).resolve().parents[3]


# ── ১. ssot_adapter — fail-open dual-write চুক্তি ─────────────────────────────


def _fake_supabase(monkeypatch, *, data=None, execute_raises=None):
    """create_client মক — insert-chain ক্যাপচারসহ (deferred import পথ)।"""
    captured: dict = {}
    mod = types.ModuleType("supabase")

    def create_client(url, key):
        captured["url"], captured["key"] = url, key

        def execute():
            if execute_raises is not None:
                raise execute_raises
            return SimpleNamespace(data=data if data is not None else [{"id": "row-1", "status": "candidate"}])

        chain = SimpleNamespace(
            table=lambda t: SimpleNamespace(
                insert=lambda row: (captured.__setitem__("row", row) or SimpleNamespace(execute=execute))
            )
        )
        return chain

    mod.create_client = create_client
    monkeypatch.setitem(sys.modules, "supabase", mod)
    return captured


@pytest.fixture(autouse=True)
def _configured_supabase(monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "supabase_url", "https://fake.supabase.co", raising=False)
    monkeypatch.setattr(settings, "supabase_key", "fake-key", raising=False)


def test_ssot_empty_content_fails_without_raise():
    out = ssa.save_memory_ssot(content="   ")
    assert out["success"] is False and "content is required" in out["error"]


def test_ssot_success_path_candidate_row():
    mp = pytest.MonkeyPatch()
    try:
        captured = _fake_supabase(mp, data=[{"id": "row-9", "status": "candidate"}])
        out = ssa.save_memory_ssot(content="ব্যবহারকারী প্রিয় ভাষা বাংলা", kind="preference")
    finally:
        mp.undo()
    assert out["success"] is True and out["id"] == "row-9"
    row = captured["row"]
    assert row["status"] == "candidate"  # HITL — কখনো auto-confirm নয়
    assert row["kind"] == "preference"
    assert row["owner_id"]  # deterministic UUID
    assert captured["key"] == "fake-key"


def test_ssot_pii_stripped_before_insert():
    mp = pytest.MonkeyPatch()
    try:
        captured = _fake_supabase(mp)
        out = ssa.save_memory_ssot(content="মেইল পাঠান test.user@example.com নম্বর 01712345678")
    finally:
        mp.undo()
    assert out["success"] is True and out.get("pii_stripped") is True
    assert "test.user@example.com" not in captured["row"]["content"]
    assert "[EMAIL]" in captured["row"]["content"]


def test_ssot_unconfigured_supabase_reports_candidate_not_saved(monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "supabase_url", "", raising=False)
    out = ssa.save_memory_ssot(content="x")
    assert out["success"] is False and out["status"] == "candidate_not_saved"


def test_ssot_invalid_workspace_id_rejected():
    out = ssa.save_memory_ssot(content="x", workspace_id="not-a-uuid")
    assert out["success"] is False and "workspace_id" in out["error"]


def test_ssot_confidence_clamped():
    mp = pytest.MonkeyPatch()
    try:
        captured = _fake_supabase(mp)
        ssa.save_memory_ssot(content="x", confidence=7.5)
    finally:
        mp.undo()
    assert captured["row"]["confidence"] is None  # সীমা-বহির্ভূত → None


def test_ssot_fail_open_on_execute_error():
    mp = pytest.MonkeyPatch()
    try:
        _fake_supabase(mp, execute_raises=RuntimeError("supabase down"))
        out = ssa.save_memory_ssot(content="x")
    finally:
        mp.undo()
    assert out["success"] is False and "supabase down" in out["error"]


def test_dual_write_helpers_exist():
    assert callable(ssa.dual_write_route_memory) and callable(ssa.dual_write_learned_fact)


# ── ২. তিন ম্যানেজার = তিন স্তর (distinct-surface পিন) ────────────────────────


def test_free_tier_manager_is_the_singleton():
    m1, m2 = get_memory_manager(), get_memory_manager()
    assert isinstance(m1, FreeTierMemoryManager) and m1 is m2


def test_long_term_memory_manager_is_a_different_class():
    """নাম-ধাঁধা পিন: long_term_memory.MemoryManager ≠ memory_manager.FreeTierMemoryManager।"""
    assert LTMemoryManager is not FreeTierMemoryManager
    assert not issubclass(LTMemoryManager, FreeTierMemoryManager)
    assert not issubclass(FreeTierMemoryManager, LTMemoryManager)


def test_unified_memory_interface_is_the_facade_api():
    for method in ("store_long_term_memory", "store_long_term_memory_distilled",
                   "query_long_term_memory", "store_short_term_memory",
                   "get_short_term_memory", "save_checkpoint", "load_checkpoint"):
        assert hasattr(UnifiedMemoryInterface, method), method


# ── ৩. context_tiers — designed-not-wired অবস্থা দৃশ্যমান ──────────────────────


def test_context_tiers_l0_l1_l2_vocabulary():
    assert {t.value for t in TierLevel} >= {"L0", "L1", "L2"}


def test_context_tiers_zero_production_importers_visible():
    """roadmap-spec মডিউল আজ প্রোডাকশন-unwired — wiring হলে এই চুক্তি আপডেট বাধ্যতামূলক।"""
    wired = []
    for py in REPO_ROOT.rglob("*.py"):
        sp = str(py.relative_to(REPO_ROOT))
        if "__pycache__" in sp or ".git/" in sp or sp.startswith(("tests/", "core/tests/")):
            continue
        if "core/memory/context_tiers" in py.read_text(encoding="utf-8", errors="replace"):
            wired.append(sp)
    assert wired == [], f"context_tiers প্রোডাকশনে wire হলে ownership doc আপডেট করো: {wired}"


# ── ৪. মূল wiring pins (বদলালে doc আপডেট) ────────────────────────────────────


@pytest.mark.parametrize("rel,marker", [
    ("core/api/routes/living_brain.py", "SupabaseStore"),
    ("core/brain/reasoning_orchestrator.py", "EpisodicMemory"),
    ("core/api/routes/unified_memory_api.py", "unified_memory"),
    ("core/services/memory_service.py", "dual_write_route_memory"),
    ("core/memory/supabase_store.py", "dual_write_learned_fact"),
    ("core/memory/episodic_memory.py", "ChromaDBStore"),
])
def test_ownership_wiring_pins(rel, marker):
    assert marker in (REPO_ROOT / rel).read_text(encoding="utf-8"), f"{rel} rewired → doc আপডেট"
