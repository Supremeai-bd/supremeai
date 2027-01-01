"""Injury forensics + operator diagnostics (#3246).

The live incident this pins: the gateway answered 502 "All sovereign AI
providers and stealth relays are currently unavailable" while /readyz said
"ready" and Render's log stream showed NO provider-level error line — so
nobody could tell WHICH key was benched or WHY (auth / rate_limit / payment /
server_error). The bench decision was logged once (a warning line that drains
away) and the structured state was lost.

The rule now:

* every report_injury records the bench reason + HTTP status + timestamp ON
  the slot (forensics survive the log drain);
* squad.stats() surfaces them per-provider as ``benched_detail`` — only for
  slots actually cooling down with a recorded injury (a quota-exhausted slot
  without an injury stays invisible);
* report_success clears the forensics — a proven-successful slot has no live
  injury to report;
* /internal/status exposes the full per-provider map as ``provider_detail``
  (operator-gated surface only), and ``provider_detail`` is listed in
  OPERATOR_ONLY_FIELDS so assert_no_operator_fields structurally blocks it
  from drifting back to the public probes;
* a failed Infisical hydration boots the gateway WITHOUT vault keys — that
  boots-to-502 path must log at ERROR, not silently/warning-level.
"""

from __future__ import annotations

import time
import unittest
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from gateway.service.pool import KeySlot, ProviderKeyPool
from gateway.service.status_publication import assert_no_operator_fields


def _make_pool(name="test", slots=None):
    pool = ProviderKeyPool.__new__(ProviderKeyPool)
    pool.provider = name
    pool.prefixes = ["TEST_API_KEY"]
    pool.slots = slots or []
    pool._index = 0
    return pool


def _slot(name="k", provider="test", **kwargs):
    return KeySlot(name=name, key=f"key-{name}", provider=provider, **kwargs)


# --- slot-level forensics -----------------------------------------------------


def test_report_injury_records_forensics():
    pool = _make_pool()
    slot = _slot()
    before = time.time()
    pool.report_injury(slot, 401)
    assert slot.last_injury_reason == "auth_exhausted"
    assert slot.last_injury_status == 401
    assert slot.last_injury_at == pytest.approx(before, abs=5)


def test_report_injury_429_records_rate_limit():
    pool = _make_pool()
    slot = _slot()
    pool.report_injury(slot, 429)
    assert slot.last_injury_reason == "rate_limit"
    assert slot.last_injury_status == 429


def test_report_success_clears_forensics():
    pool = _make_pool()
    slot = _slot()
    pool.report_injury(slot, 401)
    pool.report_success(slot)
    assert slot.last_injury_reason is None
    assert slot.last_injury_status is None
    assert slot.last_injury_at == 0.0


# --- stats() surfacing --------------------------------------------------------


def test_stats_surface_benched_detail_for_cooling_slot():
    pool = _make_pool()
    slot = _slot()
    pool.slots = [slot]
    pool.report_injury(slot, 403)

    squad_stats = {"providers": {}}
    squad_stats["providers"]["test"] = _pool_summary(pool)
    detail = squad_stats["providers"]["test"]["benched_detail"]
    assert slot.name in detail
    assert detail[slot.name]["reason"] == "auth_exhausted"
    assert detail[slot.name]["status"] == 403
    assert detail[slot.name]["cooldown_remaining_s"] > 0


def test_stats_omits_quota_exhausted_without_injury():
    pool = _make_pool()
    slot = _slot(remaining_free=0)  # unhealthy via quota, never injured
    pool.slots = [slot]
    summary = _pool_summary(pool)
    assert summary["cooling_down"] == 1
    assert summary["benched_detail"] == {}  # no recorded injury → invisible


def test_stats_omits_recovered_slot():
    pool = _make_pool()
    slot = _slot()
    pool.slots = [slot]
    pool.report_injury(slot, 500)
    # Bench seat expires with time; probation ends only with a real success.
    # Simulate a fully recovered slot: bench expired, then a request worked.
    slot.cooldown_until = 0.0
    pool.report_success(slot)
    summary = _pool_summary(pool)
    assert summary["healthy"] == 1
    assert summary["benched_detail"] == {}


def _pool_summary(pool):
    """Mirror FederationSquad.stats() per-provider block (single shape source)."""
    from gateway.service.pool import FederationSquad

    squad_like = FederationSquad.__new__(FederationSquad)
    squad_like.pools = {"test": pool}
    return squad_like.stats()["providers"]["test"]


# --- operator surface + structural guard --------------------------------------


class InternalStatusForensicsTest(unittest.TestCase):
    def setUp(self):
        from service import auth_verification
        from service.app import app
        from service.pool import squad

        self.app = app
        self.squad = squad
        # _require_operator_key exact-matches OPERATOR_KEYS (import-time env set),
        # so patch the module attribute directly — env-only patches cannot
        # repopulate an already-built set.
        fixture = patch.object(auth_verification, "OPERATOR_KEYS", {"fixture-operator-key"})
        fixture.start()
        self.addCleanup(fixture.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_internal_status_exposes_provider_detail_with_benched_slot(self):
        pool = self.squad.pools.get("gemini")
        slot = KeySlot(name="FORENSICS_FIXTURE_KEY", key="fixture-key-123", provider="gemini")
        original_slots = pool.slots
        self.addCleanup(setattr, pool, "slots", original_slots)
        pool.slots = [slot]
        pool.report_injury(slot, 429)

        resp = self.client.get(
            "/internal/status", headers={"x-supremeai-key": "fixture-operator-key"}
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("provider_detail", data)
        gemini_detail = data["provider_detail"].get("gemini", {})
        self.assertIn("FORENSICS_FIXTURE_KEY", gemini_detail.get("benched_detail", {}))
        bench = gemini_detail["benched_detail"]["FORENSICS_FIXTURE_KEY"]
        self.assertEqual(bench["reason"], "rate_limit")
        self.assertEqual(bench["status"], 429)

    def test_internal_status_unauth_is_401(self):
        resp = self.client.get("/internal/status")
        self.assertEqual(resp.status_code, 401)

    def test_public_healthz_has_no_fleet_detail(self):
        resp = self.client.get("/healthz")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertNotIn("provider_detail", data)
        self.assertNotIn("providers", data)
        self.assertNotIn("total_keys", data)

    def test_structural_guard_blocks_provider_detail_on_public_surface(self):
        with pytest.raises(ValueError):
            assert_no_operator_fields({"provider_detail": {}})


# --- hydrate fail-loud (#3246) -------------------------------------------------


class HydrateFailLoudTest(unittest.TestCase):
    """A gateway that boots without vault keys must SAY so at ERROR level.

    The live incident: api-blue/green hydrated 402 secrets, but the same silent
    `return 0` paths would have hidden a hydration outage entirely (the #3246
    proposal). These tests pin the fail-loud contract without any network.
    """

    def _run(self, case: str):
        from gateway.service.app import hydrate_vault_secrets

        env = {
            "INFISICAL_CLIENT_ID": "fixture-client-id",
            "INFISICAL_CLIENT_SECRET": "fixture-client-secret",
            "INFISICAL_WORKSPACE_ID": "fixture-workspace",
        }

        class _FixtureClient:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, *a, **k):
                if case == "exception":
                    raise RuntimeError("vault unreachable")
                return type("R", (), {"raise_for_status": lambda self: None, "json": lambda self: {}})()

        with patch.dict("os.environ", env), patch("httpx.AsyncClient", _FixtureClient):
            import asyncio

            with self.assertLogs("supremeai.gateway", level="ERROR") as captured:
                loaded = asyncio.run(hydrate_vault_secrets())
        self.assertEqual(loaded, 0)
        joined = "\n".join(captured.output)
        self.assertIn("hydration FAILED", joined)
        if case == "exception":
            self.assertIn("RuntimeError", joined)

    def test_hydrate_exception_logs_error(self):
        self._run("exception")

    def test_hydrate_missing_token_logs_error(self):
        self._run("no-token")


if __name__ == "__main__":
    unittest.main()
