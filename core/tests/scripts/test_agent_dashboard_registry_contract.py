"""#1635 — agent_dashboard.py registry/live contract tests.

বাংলা: ``docs/master_docs/AGENT_SLOT_REGISTRY.yaml`` একটি ops-আর্টিফ্যাক্ট —
গিট-ট্রিতে সবসময় নেই। এই suite-টি ``core/tests/conftest.py``-এর
collection-gate দ্বারা গেট করা: registry থাকলে স্বাভাবিকভাবেই collect+run হয়,
না থাকলে collect-ই হয় না (সৎ অনুপস্থিতি — নতুন skip-marker constitution
test_guard-ব্লকড)। registry-নির্ভর roster/rows/live-smoke চুক্তিগুলো এখানে:

* roster building (legacy + dynamic merge) — agent-3 live-tower চুক্তি
  (ROOT-CAUSE #2723: agent-1/agent-2 decommissioned, roster শুধু active slot);
* row building — ACTIVE/STALE/IDLE + claim-marker warnings;
* offline end-to-end + CLI zero-exit live smoke।

pure-logic টেস্টগুলো (roster parsing, rendering, gh_available mock চুক্তি)
registry ছাড়াই চলে — ওরা test_agent_dashboard.py-তে অক্ষত।
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "agents" / "agent_dashboard.py"
REGISTRY = Path(__file__).resolve().parents[3] / "docs" / "master_docs" / "AGENT_SLOT_REGISTRY.yaml"

_spec = importlib.util.spec_from_file_location("agent_dashboard", SCRIPT)
ad = importlib.util.module_from_spec(_spec)
sys.modules["agent_dashboard"] = ad
_spec.loader.exec_module(ad)


NOW = datetime(2026, 9, 27, 14, 40, tzinfo=UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _roster():
    return ad.build_roster(ad.load_registry(REGISTRY))


# ─────────────────────────────────────────────────────── registry roster ──
class TestRosterRegistryContract:
    def test_registry_loads_and_roster_built(self):
        registry = ad.load_registry(REGISTRY)
        roster = ad.build_roster(registry)
        names = [s.name for s in roster]
        # Legacy slots from the registry (issue #1635 mock uses these).
        assert "agent-3" in names
        agent3 = next(s for s in roster if s.name == "agent-3")
        assert agent3.role == "coder-1"
        # Branch tokens must cover both legacy + post-migration naming.
        assert agent3.matches_branch("coder-1-issue-1635")
        assert agent3.matches_branch("agent-3-coder-1")
        # ROOT-CAUSE #2723-চুক্তি-পিন: agent-1/agent-2 live-tower থেকে
        # decommissioned (active: false, registry: "absent from live tower as
        # of 2026-09-30") — roster শুধু active slot-ই বহন করে।
        assert "agent-1" not in names
        assert "agent-2" not in names


# ────────────────────────────────────────────────────────── row building ──
class TestBuildRows:
    def test_active_claim_with_pr(self):
        agent3 = next(s for s in _roster() if s.name == "agent-3")
        claims = [
            {
                "issue": 1635,
                "title": "t",
                "created_at": _iso(NOW),
                "agent": "agent-3-coder-1",
                "claimed_at": _iso(NOW - timedelta(hours=1)),
            }
        ]
        prs = [{"number": 2200, "headRefName": "coder-1-issue-1635", "title": "t"}]
        rows, warnings = ad.build_rows([agent3], claims, prs, NOW, 4.0)
        r = rows[0]
        assert r["status"] == "ACTIVE" and r["issue"] == "#1635" and r["pr"] == "#2200"
        assert r["age"] == "1h" and not warnings

    def test_stale_claim_without_pr(self):
        agent3 = next(s for s in _roster() if s.name == "agent-3")
        claims = [
            {
                "issue": 999,
                "title": "t",
                "created_at": _iso(NOW),
                "agent": "agent-3-coder-1",
                "claimed_at": _iso(NOW - timedelta(hours=6)),
            }
        ]
        rows, warnings = ad.build_rows([agent3], claims, [], NOW, 4.0)
        assert rows[0]["status"] == "STALE" and rows[0]["stale"] is True
        assert any("stale lock" in w for w in warnings)

    def test_claim_just_under_threshold_not_stale(self):
        agent3 = next(s for s in _roster() if s.name == "agent-3")
        claims = [
            {
                "issue": 999,
                "title": "t",
                "created_at": _iso(NOW),
                "agent": "agent-3-coder-1",
                "claimed_at": _iso(NOW - timedelta(hours=3, minutes=59)),
            }
        ]
        rows, warnings = ad.build_rows([agent3], claims, [], NOW, 4.0)
        assert rows[0]["status"] == "ACTIVE" and not warnings

    def test_idle_slot_and_unknown_claimant(self):
        # ROOT-CAUSE #2723: agent-1 decommissioned — roster-এ নেই; যেকোনো
        # active slot দিয়ে idle+unknown-claimant চুক্তি অনুশীলন যায়।
        agent4 = next(s for s in _roster() if s.name == "agent-4")
        claims = [
            {"issue": 500, "title": "t", "created_at": _iso(NOW), "agent": None, "claimed_at": None}
        ]
        rows, warnings = ad.build_rows([agent4], claims, [], NOW, 4.0)
        assert rows[0]["status"] == "IDLE"
        assert any("no roster-matched claimant" in w for w in warnings)

    def test_multiple_claims_flagged(self):
        agent3 = next(s for s in _roster() if s.name == "agent-3")

        def mk(n):
            return {
                "issue": n,
                "title": "t",
                "created_at": _iso(NOW),
                "agent": "agent-3-coder-1",
                "claimed_at": _iso(NOW),
            }

        rows, warnings = ad.build_rows([agent3], [mk(1), mk(2)], [], NOW, 4.0)
        assert any("multiple claims" in w for w in warnings)


# ────────────────────────────────────────────────────────── live smoke ──
class TestLiveSmoke:
    def test_offline_dashboard_end_to_end(self):
        data = ad.collect_dashboard(REGISTRY, now=NOW, offline=True)
        assert data["offline"] is True
        assert any(r["slot"] == "agent-3" for r in data["rows"])
        json.dumps(data)  # must be JSON-serializable

    def test_cli_runs_zero_exit(self):
        import subprocess

        res = subprocess.run(
            [sys.executable, str(SCRIPT), "--offline"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert res.returncode == 0, res.stderr
        assert "AGENT DASHBOARD" in res.stdout
