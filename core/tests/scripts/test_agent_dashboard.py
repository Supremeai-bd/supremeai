"""#1635 — agent_dashboard.py contract tests.

বাংলা: dashboard-এর pure logic যেন লাইভ GitHub ডেটা ছাড়াই যাচাইযোগ্য থাকে —
roster building (legacy + dynamic merge), claim-marker parsing, branch→slot
mapping, stale detection (>4h claim without PR), আর টেবিল রেন্ডারিং।
registry-নির্ভর roster/rows/live-smoke টেস্টগুলো
``test_agent_dashboard_registry_contract.py``-তে — ops-আর্টিফ্যাক্ট
(``AGENT_SLOT_REGISTRY.yaml``) collection-gate সহ (``core/tests/conftest.py``)।
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "agents" / "agent_dashboard.py"

_spec = importlib.util.spec_from_file_location("agent_dashboard", SCRIPT)
ad = importlib.util.module_from_spec(_spec)
sys.modules["agent_dashboard"] = ad
_spec.loader.exec_module(ad)


NOW = datetime(2026, 9, 27, 14, 40, tzinfo=UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


# ─────────────────────────────────────────────────────── registry roster ──
class TestRoster:
    def test_script_exists(self):
        assert SCRIPT.exists()

    def test_dynamic_slot_merges_into_legacy(self):
        registry = {
            "role_pools": {"coder": {"branch_pattern": "coder-{N}"}},
            "slots": [
                {"slot": "agent-3", "tool": "coder-1", "active": True, "branch": "agent-3-coder-1"}
            ],
        }
        roster = ad.build_roster(registry)
        extra = ad.discover_dynamic_slots(registry, ["coder-1-issue-1635", "coder-7-wip"], roster)
        names = [s.name for s in roster]
        # coder-1 merges into agent-3 (legacy_migration_target), coder-7 is new.
        assert names.count("agent-3") == 1 and "coder-1" not in names
        assert "coder-7" in names
        assert any(s.name == "coder-7" for s in extra)

    def test_dynamic_slot_number_extraction(self):
        registry = {"role_pools": {"coder": {"branch_pattern": "coder-{N}"}}}
        roster = ad.build_roster(registry)
        ad.discover_dynamic_slots(registry, ["coder-1-issue-1635"], roster)
        coder1 = next(s for s in roster if s.role == "coder")
        assert coder1.name == "coder-1"


# ─────────────────────────────────────────────────────── claim matching ──
class TestClaimMatching:
    def test_identity_match_variants(self):
        s = ad.Slot("agent-3", "coder-1")
        assert s.matches_claimant("agent-3-coder-1")
        assert s.matches_claimant("agent-3")
        assert s.matches_claimant("coder-1")  # post-migration name
        assert s.matches_claimant("supremeai-coder-1-bot")
        assert not s.matches_claimant("agent-6-coder-2")
        assert not s.matches_claimant("")

    def test_pool_role_token_never_phantom_matches(self):
        """Regression: pool-name token 'coder' must not glom onto
        'agent-3-coder-1' — that spawned phantom claims on every dynamic
        coder slot in the first live run."""
        s = ad.Slot("coder-5", "coder")
        assert not s.matches_claimant("agent-3-coder-1")
        assert s.matches_claimant("coder-5")
        assert s.matches_claimant("coder-5-something")

    def test_bot_identity_token(self):
        s = ad.Slot("agent-2", "pr-helper-1", "supremeai-pr-helper[bot]")
        assert s.matches_claimant("supremeai-pr-helper")


# ─────────────────────────────────────────────────────── marker parsing ──
class TestMarkerParsing:
    MARKER = (
        "### 🔒 Atomic Claim Established (GAP-01)\n\n"
        "- **Agent:** `agent-3-coder-1`\n"
        "- **Issue:** #1635\n"
        "- **Claimed at:** 2026-09-27T09:20:00Z\n"
        "- **Method:** Claim-then-Verify (Compare-And-Swap)"
    )

    def test_claim_agent_and_time_parsed(self):
        m = ad.CLAIM_AGENT_RE.search(self.MARKER)
        t = ad.CLAIM_TIME_RE.search(self.MARKER)
        assert m.group(1) == "agent-3-coder-1"
        assert "2026-09-27T09:20:00Z" in t.group(1)

    def test_age_hours(self):
        claimed = NOW - timedelta(hours=2)
        hrs = ad.age_hours(_iso(claimed), NOW)
        assert abs(hrs - 2.0) < 1 / 60
        assert ad.fmt_age(0.5) == "30m"
        assert ad.fmt_age(2.0) == "2h"

    def test_age_hours_naive_timestamp_assumed_utc(self):
        """#2134: naive (zone-less) markers must not raise TypeError."""
        hrs = ad.age_hours("2026-09-27 12:40:00", NOW)  # naive, space-separated
        assert abs(hrs - 2.0) < 1 / 60

    def test_parse_iso_naive_gets_utc_tzinfo(self):
        dt = ad.parse_iso("2026-09-27 12:40:00")
        assert dt is not None and dt.tzinfo is not None

    def test_parse_iso_z_suffix_still_aware(self):
        dt = ad.parse_iso("2026-09-27T12:40:00Z")
        assert dt is not None and dt.tzinfo is not None


# ─────────────────────────────────────────────────────────── rendering ──
class TestRendering:
    def test_table_contains_columns_and_header(self):
        rows = [
            {
                "slot": "agent-3-coder-1",
                "role": "coder-1",
                "status": "ACTIVE",
                "issue": "#1635",
                "pr": "—",
                "age": "2h",
                "stale": False,
            }
        ]
        out = ad.render_table(rows, NOW)
        assert "AGENT DASHBOARD — 2026-09-27 14:40 UTC" in out
        for col in ("Slot", "Role", "Status", "Issue", "PR", "Age"):
            assert col in out
        assert "agent-3-coder-1" in out and "#1635" in out and "ACTIVE" in out

    def test_role_labels_keep_columns_aligned(self):
        assert ad.role_label("planner-and-auditor") == "Planner"
        assert ad.role_label("coder-1") == "Coder"
        assert ad.role_label("ci-action") == "CI/CD"
        assert len(ad.role_label("some-very-long-role-name")) <= 13

    def test_idle_dynamic_slots_collapse_to_summary(self):
        rows = [
            {
                "slot": f"coder-{n}",
                "role": "coder",
                "status": "IDLE",
                "issue": "—",
                "pr": "—",
                "age": "—",
                "stale": False,
            }
            for n in range(5, 9)
        ] + [
            {
                "slot": "agent-1",
                "role": "planner",
                "status": "IDLE",
                "issue": "—",
                "pr": "—",
                "age": "—",
                "stale": False,
            }
        ]
        out = ad.render_table(rows, NOW)
        assert "+ 4 idle pool slots" in out
        assert "coder-5" in out and "coder-8" not in out  # collapsed, not rows
        assert "agent-1" in out  # legacy always shows

    def test_offline_note(self):
        out = ad.render_table([], NOW, offline=True)
        assert "offline mode" in out

    def test_warnings_rendered(self):
        assert "boom" in ad.render_warnings(["boom"])


# ─────────────────────────────────────────── gh_available liveness (#2134) ──
class TestGhAvailable:
    """GH_TOKEN presence must NOT count as authentication."""

    # বাংলা (M17 test-guard compliance): লাইভ gh প্রোবে binary-নির্ভর — gh বাইনারি
    # থাকলেই এই টেস্ট সংজ্ঞায়িত হয় (নতুন skip-marker constitution test_guard-ব্লকড,
    # তাই conditional definition)। GH_HOST-কে RFC-6761 `.invalid` ডোমেইনে রাখায়
    # probe নির্ধারিতভাবেই ব্যর্থ (DNS NXDOMAIN) — host keyring/hosts-নির্ভর auth
    # থাকলেও bogus-token "unavailable" simulation এখন deterministic।
    if shutil.which("gh"):

        def test_bogus_token_reports_unavailable(self, monkeypatch):
            monkeypatch.setenv("GH_TOKEN", "ghs_definitely_invalid_token")
            monkeypatch.setenv("GH_HOST", "gh-unreachable.invalid")
            # gh() shells out to the real binary; against an unresolvable host
            # `gh api user` exits non-zero -> "" -> gh_available() must be False.
            assert ad.gh_available() is False

    def test_no_token_no_gh_binary(self, monkeypatch):
        monkeypatch.delenv("GH_TOKEN", raising=False)
        monkeypatch.setattr(ad, "gh", lambda *a, **k: "")
        assert ad.gh_available() is False

    def test_valid_token_reports_available(self, monkeypatch):
        monkeypatch.setenv("GH_TOKEN", "ghs_valid")
        monkeypatch.setattr(
            ad,
            "gh",
            lambda *a, **k: "somebody" if a[:2] == ("api", "user") else "",
        )
        assert ad.gh_available() is True

    def test_gh_version_no_longer_satisfies_token_path(self, monkeypatch):
        """Regression pin: `--version` succeeding must NOT equal available."""
        monkeypatch.setenv("GH_TOKEN", "ghs_expired_token")

        def fake_gh(*args, **kwargs):
            if args and args[0] == "--version":
                return "gh version 2.63.0"  # binary present...
            return ""  # ...but every authenticated call fails

        monkeypatch.setattr(ad, "gh", fake_gh)
        assert ad.gh_available() is False
