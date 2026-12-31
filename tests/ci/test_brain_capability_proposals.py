#!/usr/bin/env python3
"""tests/ci/test_brain_capability_proposals.py — capability-proposal CLI-চুক্তি।

বাংলা: brain_capability_proposals.py = brain-capability প্রস্তাবনার অ্যাডমিন-CLI
(propose → list → approve/reject → install-approved)। ভারী core-deps
(capability_onboarding) hermetic রাখতে স্টাব করা হয় — টেস্ট যাচাই করে
পিওর-সহায়কগুলোর চুক্তি: _resolve_id-র অস্পষ্টতা-নিয়ম, list/approve-এর প্রবাহ ও
install-approved-এর প্রতিবেদন।
"""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops" / "ci" / "brain_capability_proposals.py"


class _FakeOnb:
    """capability_onboarding-এর প্রয়োজনীয় পৃষ্ঠের ন্যূনতম স্টাব।"""

    def __init__(self):
        self.store: list[dict] = []
        self.staging: list[dict] = []
        self.decisions: list[tuple[str, bool, str, str | None]] = []

    def store_path(self):
        return "store.json"

    def staging_path(self):
        return "staging.json"

    def load_store(self, _p):
        return self.store

    def save_store(self, _p, rows):
        self.store = rows

    def load_staging(self, _p):
        return self.staging

    def save_staging(self, _p, rows):
        self.staging = rows

    def make_proposals(self, recs, catalog, existing, now):
        # বাংলা: সত্যিকারের ডিডাপ্লিকেশন-চুক্তির প্রতিধ্বনি — আইডি-ভিত্তিক
        have = {r["id"] for r in existing}
        out = []
        for r in recs:
            if r.get("id") not in have:
                out.append({"id": r["id"], "name": r.get("name", "?"), "status": "pending",
                            "score": r.get("score", 0), "matched_needs": r.get("needs", []),
                            "safety": {"eligible": True, "blockers": []}, "created_at": now})
        return out

    def decide(self, rows, pid, approve, by, override_reason=None, now=""):
        target = next(r for r in rows if r["id"] == pid)
        target["status"] = "approved" if approve else "rejected"
        self.decisions.append((pid, approve, by, override_reason))

    def apply_installs(self, rows, staging, now):
        installed = [r for r in rows if r["status"] == "approved"]
        for r in installed:
            r["installed_at"] = now
        return {"installed": len(installed), "skipped_ineligible": 0}


@pytest.fixture()
def mod(monkeypatch, tmp_path):
    onb = _FakeOnb()
    fake_pkg = types.ModuleType("core.self_evolution")
    fake_pkg.__path__ = [str(ROOT / "apps" / "core" / "self_evolution")]
    fake_onb_mod = types.ModuleType("core.self_evolution.capability_onboarding")
    fake_onb_mod.__dict__.update({k: getattr(onb, k) for k in dir(onb) if not k.startswith("__")})
    fake_pkg.capability_onboarding = fake_onb_mod
    monkeypatch.setitem(sys.modules, "core.self_evolution", fake_pkg)
    monkeypatch.setitem(sys.modules, "core.self_evolution.capability_onboarding", fake_onb_mod)
    monkeypatch.setitem(sys.modules, "core", types.ModuleType("core"))

    # বাংলা: scout-স্টাব — build_report কেবল রেকমেন্ডেশন-ফিল্টার ফেরায়
    fake_scout = types.ModuleType("ops.ci.brain_capability_scout")
    fake_scout.build_report = (
        lambda catalog, report, shadow, compare, top=3: {"recommendations": [
            {"id": f"cap-{i}", "name": f"Capability {i}", "score": 9 - i, "needs": ["n1"]}
            for i in range(top)]}
    )
    fake_scout._load_json = lambda p: json.loads(Path(p).read_text()) if p else None
    ops_ci = types.ModuleType("ops.ci")
    ops_ci.__path__ = [str(ROOT / "ops" / "ci")]
    monkeypatch.setitem(sys.modules, "ops.ci", ops_ci)
    monkeypatch.setitem(sys.modules, "ops.ci.brain_capability_scout", fake_scout)

    spec = importlib.util.spec_from_file_location("brain_capability_proposals", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m._onb = onb
    return m, onb, tmp_path


class TestResolveId:
    def test_exact_match_wins(self, mod):
        m, _, _ = mod
        rows = [{"id": "cap-1"}, {"id": "cap-10"}]
        assert m._resolve_id(rows, "cap-1")["id"] == "cap-1"

    def test_unique_prefix_resolves(self, mod):
        m, _, _ = mod
        rows = [{"id": "cap-abc"}, {"id": "cap-xyz"}]
        assert m._resolve_id(rows, "cap-ab")["id"] == "cap-abc"

    def test_ambiguous_prefix_exits(self, mod):
        m, _, _ = mod
        rows = [{"id": "cap-a1"}, {"id": "cap-a2"}]
        with pytest.raises(SystemExit, match="ambiguous"):
            m._resolve_id(rows, "cap-a")

    def test_missing_id_exits(self, mod):
        m, _, _ = mod
        with pytest.raises(SystemExit, match="not found"):
            m._resolve_id([{"id": "x"}], "cap-zzz")


class TestCli:
    def _catalog(self, tmp_path):
        c = tmp_path / "catalog.json"
        c.write_text(json.dumps([{"id": "cap-1", "name": "C1"}]), encoding="utf-8")
        return str(c)

    def test_list_empty_store_prints_honest(self, mod, capsys):
        m, onb, tmp_path = mod
        rc = m.main(["--store", "s.json", "--catalog", self._catalog(tmp_path), "list"])
        assert rc == 0
        assert "কোনো proposal নেই" in capsys.readouterr().out

    def test_list_status_filter(self, mod, capsys):
        m, onb, tmp_path = mod
        onb.store = [{"id": "a", "status": "pending", "name": "A", "score": 1,
                      "matched_needs": [], "safety": {"eligible": True, "blockers": []}},
                     {"id": "b", "status": "approved", "name": "B", "score": 2,
                      "matched_needs": [], "safety": {"eligible": True, "blockers": []}}]
        rc = m.main(["--store", "s.json", "--catalog", self._catalog(tmp_path),
                     "list", "--status", "approved"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "b [approved]" in out and "a [pending]" not in out

    def test_approve_flow_records_decision(self, mod, capsys):
        m, onb, tmp_path = mod
        onb.store = [{"id": "cap-1", "status": "pending", "name": "C1", "score": 5,
                      "matched_needs": [], "safety": {"eligible": True, "blockers": []}}]
        rc = m.main(["--store", "s.json", "--staging", "st.json", "--catalog", self._catalog(tmp_path),
                     "approve", "cap-1", "--by", "admin@x"])
        assert rc == 0
        assert onb.store[0]["status"] == "approved"
        assert onb.decisions == [("cap-1", True, "admin@x", None)]
        assert "cap-1 → approved by admin@x" in capsys.readouterr().out

    def test_propose_creates_pending_rows(self, mod, capsys):
        m, onb, tmp_path = mod
        rc = m.main(["--store", "s.json", "--staging", "st.json", "--catalog", self._catalog(tmp_path),
                     "propose", "--top", "2"])
        assert rc == 0
        ids = [r["id"] for r in onb.store]
        assert ids == ["cap-0", "cap-1"] and all(r["status"] == "pending" for r in onb.store)
        assert "2 new proposal(s)" in capsys.readouterr().out

    def test_propose_dedupes_existing(self, mod):
        m, onb, tmp_path = mod
        onb.store = [{"id": "cap-0", "status": "pending", "name": "C0", "score": 9,
                      "matched_needs": [], "safety": {"eligible": True, "blockers": []}}]
        m.main(["--store", "s.json", "--staging", "st.json", "--catalog", self._catalog(tmp_path),
                "propose", "--top", "2"])
        assert [r["id"] for r in onb.store] == ["cap-0", "cap-1"]

    def test_install_approved_reports_counts(self, mod, capsys):
        m, onb, tmp_path = mod
        onb.store = [{"id": "cap-1", "status": "approved", "name": "C1", "score": 5,
                      "matched_needs": [], "safety": {"eligible": True, "blockers": []}}]
        rc = m.main(["--store", "s.json", "--staging", "st.json", "--catalog", self._catalog(tmp_path),
                     "install-approved"])
        assert rc == 0
        assert "installed=1 skipped_ineligible=0" in capsys.readouterr().out
        assert onb.store[0]["installed_at"]
