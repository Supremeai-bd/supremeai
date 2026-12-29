"""Roadmap O4 (2026-12-29): SLO catalog + error budget accounting tests.

`ops/monitoring/slo_catalog.py` হলো SLI/SLO definitions-এর SSOT। চুক্তি:
  * catalog-এর প্রতিটি definition-এ runbook থাকতে হবে (roadmap O5);
  * budget consumed = bad_fraction / allowed_bad_ratio, ≥1 → exhausted verdict;
  * অজানা service/SLI sample মানে ভুল — KeyError (নীরব পাস নয়);
  * roadmap SLO ≥99.5% API availability টার্গেট ক্যাটালগেই লক থাকবে।
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ops" / "monitoring"))

from slo_catalog import (  # noqa: E402
    SLO_CATALOG,
    BudgetStatus,
    ServiceMetricSample,
    SliType,
    coverage_report,
    error_budget_status,
)


def test_catalog_has_runbooks_and_targets():
    assert len(SLO_CATALOG) >= 5
    assert coverage_report()["all_have_runbook"] is True
    api = next(d for d in SLO_CATALOG if d.service == "api-gateway" and d.sli is SliType.AVAILABILITY)
    assert api.target == 0.995, "roadmap SLO ≥99.5% for API availability must stay locked in the catalog"


def test_budget_fresh_when_within_target():
    sample = ServiceMetricSample("api-gateway", SliType.AVAILABILITY, good_fraction=0.999, sample_window_days=28)
    status = error_budget_status(sample)
    assert isinstance(status, BudgetStatus)
    assert status.exhausted is False
    assert status.budget_consumed_ratio < 0.75
    assert status.verdict == "HEALTHY"


def test_budget_warning_at_75pct_threshold():
    # target 0.995 → allowed_bad 0.005; good 0.99625 → bad 0.00375 → 75% consumed
    sample = ServiceMetricSample("api-gateway", SliType.AVAILABILITY, good_fraction=0.99625, sample_window_days=28)
    status = error_budget_status(sample)
    assert status.budget_consumed_ratio == pytest.approx(0.75, abs=0.001)
    assert status.verdict.startswith("BUDGET_WARNING")


def test_budget_exhausted_below_target():
    sample = ServiceMetricSample("api-gateway", SliType.AVAILABILITY, good_fraction=0.99, sample_window_days=28)
    status = error_budget_status(sample)
    assert status.exhausted is True
    assert "roadmap O5" in status.verdict


def test_unknown_sample_is_hard_error():
    bogus = ServiceMetricSample("not-a-service", SliType.AVAILABILITY, good_fraction=0.99, sample_window_days=28)
    with pytest.raises(KeyError, match="SLO_CATALOG"):
        error_budget_status(bogus)


def test_per_service_targets_explain_aggregate_discrepancy():
    # বাংলা (roadmap O1): Cloudflare aggregate 11/12 healthy কিন্তু direct probe
    # healthy — এই discrepancy-র ব্যাখ্যা হলো per-service SLO আলাদা; aggregate
    # কোনো SLI নয়। তাই একই SLI-এর service-ভিত্তিক targets থাকতেই হবে।
    availability = [d for d in SLO_CATALOG if d.sli is SliType.AVAILABILITY]
    assert len(availability) >= 4
    assert len({d.service for d in availability}) == len(availability)
