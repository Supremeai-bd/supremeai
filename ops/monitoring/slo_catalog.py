"""slo_catalog.py — SLI/SLO definitions + error budget accounting (roadmap O4).

বাংলা (roadmap 09 — Observability, O4 "SLI/SLO এবং error-budget tracking",
2026-12-29): এই মডিউল হলো SLO catalog-এর SSOT — কোন service-এর কোন SLI, কী
target, কী window, এবং error budget কেমন খরচ হচ্ছে।

Design notes:
  * Definitions এখানে; মেট্রিক মান বাইরে থেকে আসে (`ServiceMetricSample`), তাই
    মডিউলটা pure ও offline-testable। live feed (Prometheus/Render metrics) পরের
    slice-এ এই catalog কে খাওয়াবে — wire format এখানেই লক করা।
  * Error budget: window_target-এর ভিত্তিতে `allowed_bad_ratio = 1 - target`;
    budget_consumed = bad_ratio / allowed_bad_ratio। ≥1 মানে budget exhausted
    → roadmap O5-র alert/runbook গেটের শর্ত।
  * Cloudflare aggregate (11/12 healthy) vs direct-probe healthy discrepancy-র
    জন্য O1-এর চুক্তি: per-service target আলাদা থাকে, aggregate কখনো SLI নয়।
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class SliType(StrEnum):
    AVAILABILITY = "availability"
    LATENCY = "latency"
    ERROR_RATE = "error_rate"
    SUCCESS_RATE = "success_rate"


@dataclass(frozen=True)
class SloDefinition:
    service: str
    sli: SliType
    target: float  # 0..1 — good fraction (latency-র ক্ষেত্রে কাটঅফ-মিলনের হার)
    window_days: int
    description: str
    runbook: str


# বাংলা: catalog একমাত্র SSOT — নতুন service/target এখানেই যোগ হবে, কেউ স্থানীয়
# কপিতে SLO বানাবে না। Runbook pointer থাকা বাধ্যতামূলক (roadmap O5)।
SLO_CATALOG: tuple[SloDefinition, ...] = (
    SloDefinition(
        service="api-gateway",
        sli=SliType.AVAILABILITY,
        target=0.995,
        window_days=28,
        description="Gateway /healthz + /readyz availability (roadmap SLO ≥99.5%)",
        runbook="docs/runbooks/api_gateway_health.md",
    ),
    SloDefinition(
        service="api-gateway",
        sli=SliType.LATENCY,
        target=0.95,
        window_days=28,
        description="p95 latency under 1500ms for user-facing API routes",
        runbook="docs/runbooks/api_gateway_health.md",
    ),
    SloDefinition(
        service="mcp-control-tower",
        sli=SliType.SUCCESS_RATE,
        target=0.97,
        window_days=28,
        description="MCP tool invocation success rate (tower-mediated calls)",
        runbook="docs/runbooks/mcp_tower_recovery.md",
    ),
    SloDefinition(
        service="agent-runtime",
        sli=SliType.SUCCESS_RATE,
        target=0.95,
        window_days=28,
        description="Agent task completion rate (task_lifecycle terminal completed fraction)",
        runbook="docs/runbooks/agent_supervisor_recovery.md",
    ),
    SloDefinition(
        service="worker",
        sli=SliType.AVAILABILITY,
        target=0.99,
        window_days=28,
        description="Worker /health availability (blue-green pair, either slot serving counts)",
        runbook="docs/runbooks/worker_health.md",
    ),
    SloDefinition(
        service="redis",
        sli=SliType.AVAILABILITY,
        target=0.999,
        window_days=28,
        description="Redis availability (roadmap: cache failure must degrade safely, not hard-fail)",
        runbook="docs/runbooks/redis_degradation.md",
    ),
    SloDefinition(
        service="supabase-db",
        sli=SliType.AVAILABILITY,
        target=0.999,
        window_days=28,
        description="Supabase primary availability (RLS-audited data plane)",
        runbook="docs/runbooks/supabase_recovery.md",
    ),
)


@dataclass(frozen=True)
class ServiceMetricSample:
    """বাংলা: এক SLI-র এক পরিমাপ — live feed এখানে mapping সরবরাহ করবে।"""

    service: str
    sli: SliType
    good_fraction: float  # 0..1
    sample_window_days: int


@dataclass(frozen=True)
class BudgetStatus:
    service: str
    sli: SliType
    target: float
    good_fraction: float
    allowed_bad_ratio: float
    budget_consumed_ratio: float  # 0 = fresh, ≥1 = exhausted
    exhausted: bool
    verdict: str


def error_budget_status(sample: ServiceMetricSample) -> BudgetStatus:
    """বাংলা: এক sample-এর budget খরচ — allowed_bad_ratio এর ভগ্নাংশ।"""
    definition = next(
        (d for d in SLO_CATALOG if d.service == sample.service and d.sli == sample.sli),
        None,
    )
    if definition is None:
        raise KeyError(f"no SLO definition for {sample.service}/{sample.sli.value} — add it to SLO_CATALOG (single SSOT)")
    allowed_bad = 1.0 - definition.target
    bad_fraction = max(0.0, 1.0 - sample.good_fraction)
    consumed = bad_fraction / allowed_bad if allowed_bad > 0 else float("inf")
    exhausted = consumed >= 1.0
    if exhausted:
        verdict = "BUDGET_EXHAUSTED — alert per roadmap O5; feature work pauses, reliability work proceeds"
    elif consumed >= 0.75:
        verdict = "BUDGET_WARNING — >75% consumed; prioritize reliability backlog"
    else:
        verdict = "HEALTHY"
    return BudgetStatus(
        service=sample.service,
        sli=sample.sli,
        target=definition.target,
        good_fraction=sample.good_fraction,
        allowed_bad_ratio=allowed_bad,
        budget_consumed_ratio=round(min(consumed, 9.9), 4),
        exhausted=exhausted,
        verdict=verdict,
    )


def coverage_report() -> dict:
    """বাংলা: প্রতিটি critical service কি catalog-ভুক্ত? (roadmap O1 readiness)।"""
    services = sorted({d.service for d in SLO_CATALOG})
    return {
        "definition_count": len(SLO_CATALOG),
        "services": services,
        "all_have_runbook": all(d.runbook.startswith("docs/runbooks/") for d in SLO_CATALOG),
        "targets_summary": {d.service: d.target for d in SLO_CATALOG},
    }


def _main(argv: list[str] | None = None) -> int:
    """বাংলা: হালকা CLI — `--help` (usage) ও `--list` (catalog সারসংক্ষেপ)।
    manual_tools.yml-এর help_safe: true চুক্তি: `--help` কোনো কাজ করে না।"""
    import argparse

    parser = argparse.ArgumentParser(
        prog="slo_catalog.py",
        description="SLO catalog SSOT (roadmap O4) — list SLI/SLO definitions and error-budget targets.",
    )
    parser.add_argument("--list", action="store_true", help="print the SLO catalog summary and exit")
    args = parser.parse_args(argv)
    if args.list:
        report = coverage_report()
        for d in SLO_CATALOG:
            print(f"{d.service:24s} {d.sli.value:12s} target={d.target} window={d.window}")
        print(f"definitions={report['definition_count']} services={len(report['services'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
