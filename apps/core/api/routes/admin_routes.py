"""Administrative observability & control routes (cloud distribution, free-tier, token budget,
GCP health/queues, rules engine, skills) plus `/api/admin/*` contract aliases.

All endpoints require an admin principal via ``api.dependencies.get_current_admin``.

বাংলা মন্তব্য (#1580): admin *login* এই মডিউলে আর নেই। Firebase/Firestore login + TOTP পথ
(firebase-login / firebase-totp-setup / -recover / -verify, Redis trusted-browser, mock-token gate)
owner সিদ্ধান্তে সরানো হয়েছে — prod-এ SDK ছিল না, কোনো caller ছিল না। সক্রিয় admin login:
``api.routes.admin_auth`` (#1585 admin-portal step-up token) ও edge ``/api/auth/verify-2fa``।
``check_totp`` / ``verify_totp_code`` এখানে কেবল backward-compatible re-export (SSOT: ``rbac``)।
"""


from core import service_container as services
from core.monitoring.logging_config import logger
from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field

from api.dependencies import get_current_admin

service_container = services
router = APIRouter()

# বাংলা মন্তব্য (#1580, owner সিদ্ধান্ত): Firebase/Firestore admin-login পথ (firebase-login,
# firebase-totp-setup/-recover/-verify, Redis trusted-browser, mock-token gate) সরানো হয়েছে —
# prod-এ SDK কখনো ছিল না (সবসময় 401), কোনো frontend caller ছিল না। সক্রিয় admin login:
# `api.routes.admin_auth` (#1585 admin-portal step-up token) ও edge `/api/auth/verify-2fa`।


@router.get("/admin/cloud-distribution")
def cloud_distribution(_admin: dict = Depends(get_current_admin)):
    return {
        "distribution": services.parallel_router.get_distribution_stats(),
        "total_requests": sum(
            p["current_requests"] for p in services.parallel_router.PROVIDERS.values()
        ),
        "active_providers": sum(
            1 for p in services.parallel_router.PROVIDERS.values() if p["status"] == "active"
        ),
        "strategy": "parallel_active_active",
        "rebalance_interval": "1 hour",
    }


@router.get("/admin/free-tier-status")
def free_tier_status(_admin: dict = Depends(get_current_admin)):
    from core.llm.free_tier_tracker import get_tracker

    tracker = get_tracker()
    return tracker.get_status()


@router.get("/admin/free-tier-status/{provider}")
def free_tier_provider_status(provider: str, _admin: dict = Depends(get_current_admin)):

    from core.llm.free_tier_tracker import get_tracker

    tracker = get_tracker()
    status = tracker.get_provider_status(provider)
    if status is None:
        raise HTTPException(status_code=404, detail=f"Provider '{provider}' not tracked")
    return status


@router.post("/admin/free-tier-pause/{provider}")
def free_tier_pause_provider(
    provider: str,
    payload: dict = Body(default={"seconds": 60}),
    _admin: dict = Depends(get_current_admin),
):
    from core.llm.free_tier_tracker import get_tracker

    seconds = float(payload.get("seconds", 60))
    tracker = get_tracker()
    tracker.mark_rate_limited(provider, pause_seconds=seconds)
    logger.warning(f"Admin {_admin.get('sub')} paused provider '{provider}' for {seconds}s")
    return {"status": "paused", "provider": provider, "seconds": seconds}


@router.post("/admin/free-tier-override/{provider}")
def free_tier_override_limits(
    provider: str,
    payload: dict = Body(...),
    _admin: dict = Depends(get_current_admin),
):
    from core.llm.free_tier_tracker import get_tracker

    tracker = get_tracker()
    tracker.override_limits(provider, payload)
    logger.warning(f"Admin {_admin.get('sub')} overrode limits for '{provider}': {payload}")
    return {"status": "updated", "provider": provider, "new_limits": payload}


@router.get("/admin/token-budget-stats")
def token_budget_stats(_admin: dict = Depends(get_current_admin)):
    from core.llm.token_budget import get_budget_manager

    manager = get_budget_manager()
    return manager.get_stats()


@router.get("/gcp/health")
def gcp_health(_admin: dict = Depends(get_current_admin)):
    return {
        "status": "ok",
        "cloud_run": services.gcp_router.health_check(timeout=3),
        "firestore_mode": services.verification_queue.provider,
        "pubsub_mode": services.gcp_pubsub_queue.provider,
        "cloud_functions": services.cloud_function_client.get_config(),
    }


@router.get("/gcp/verification-queue/stats")
def gcp_verification_queue_stats(_admin: dict = Depends(get_current_admin)):
    return services.verification_queue.stats()


@router.get("/gcp/pubsub/stats")
def gcp_pubsub_stats(_admin: dict = Depends(get_current_admin)):
    return services.gcp_pubsub_queue.stats()


@router.get("/admin/rules", deprecated=True)
def get_admin_rules(_admin: dict = Depends(get_current_admin)):
    """Deprecated alias of GET /admin-api/rules (issue #1497).

    Both paths are backed by the SAME services.rules_engine instance, so
    behavior cannot drift — but /admin-api/rules (CommandCenter/RulesEnginePanel
    contract, core/effective_policy-aware) is the canonical surface. New callers
    must use the canonical path; this legacy shape is retained for contract
    compatibility only.
    """
    return services.rules_engine.rules


@router.post("/admin/rules", deprecated=True)
def post_admin_rules(payload: dict = Body(...), _admin: dict = Depends(get_current_admin)):
    """Deprecated alias of POST /admin-api/rules (issue #1497).

    Single source of truth: services.rules_engine.save_rules — identical to the
    canonical endpoint. Retained for legacy-contract compatibility only.
    """
    new_rules = payload.get("rules")
    if new_rules:
        success = services.rules_engine.save_rules(new_rules)
        if success:
            return {"status": "success"}
    return {"status": "error", "message": "Failed to save rules"}


@router.get("/skills")
def get_skills(_admin: dict = Depends(get_current_admin)):
    return {
        "web_scraper": {
            "name": "web_scraper",
            "version": "1.0.0",
            "description": "Scrapes website contents using BeautifulSoup.",
        },
        "csv_exporter": {
            "name": "csv_exporter",
            "version": "1.0.0",
            "description": "Exports tabular data to CSV using pandas.",
        },
    }


# বাংলা মন্তব্য: core.security.authentication.rbac হলো check_totp-এর একক SSOT (কোনো gateway import নয়)।
try:
    from core.security.authentication.rbac import check_totp
except ImportError:
    from security.authentication.rbac import check_totp

# Backward-compatible alias for check_totp
verify_totp_code = check_totp


@router.get("/api/health-aggregation")
async def health_aggregation_contract(admin: dict = Depends(get_current_admin)):
    """Issue #1475 contract alias: GET /api/health-aggregation.

    The real implementation lives in api.routes.health_aggregation (mounted at
    /admin-api/health-aggregation). This prefix-less router can serve the
    absolute contract path directly; it reuses the very same handler, so both
    URLs always report identical, real service-health data under admin auth.
    """
    from api.routes.health_aggregation import get_health_aggregation

    return await get_health_aggregation()


# FIX (CI red 36219425476, follow-up of #1510): the three #1493 contract
# aliases below (traffic/kill-switch, tenant-limits GET/PUT) were RE-ADDED by
# #1510 with quoted annotations ("CloudNodeTarget"/"TenantLimitUpdate") that
# are not importable in this module's namespace — ruff F821 ×2, OpenAPI
# ForwardRef blow-up (test_app_contract) AND a full ×2 double registration
# (test_router_mount_hygiene). The canonical, self-contained versions live
# further down this file (classes _ContractCloudNodeTarget + local imports).
# Keep exactly one definition of each — this block is the duplicate, so it is
# removed, not the original.


class _ContractCloudNodeTarget(BaseModel):
    """Body of POST /api/admin/traffic/kill-switch (same shape as cloud_mesh)."""

    target_node: str


class _ContractSmellCheckRequest(BaseModel):
    """Body of POST /api/admin/cloud-mesh/smell-check (same shape as tools_ops)."""

    path: str
    thresholds: dict[str, int] | None = None


@router.post("/api/admin/cloud-mesh/smell-check")
async def cloud_mesh_smell_check_contract_alias(
    payload: _ContractSmellCheckRequest, admin: dict = Depends(get_current_admin)
):
    """Issue #1493 contract alias: POST /api/admin/cloud-mesh/smell-check.

    The codebase's real smell-check implementation is POST /tools/smell-check
    (api.routes.tools_ops, admin-gated). Route the contract path to it instead
    of leaving a misleading 404."""
    from api.routes.tools_ops import SmellCheckRequest as _RealRequest
    from api.routes.tools_ops import smell_check as _real_smell_check

    return await _real_smell_check(_RealRequest(path=payload.path, thresholds=payload.thresholds))


@router.post("/api/admin/traffic/kill-switch")
async def traffic_kill_switch_contract_alias(
    payload: _ContractCloudNodeTarget, admin: dict = Depends(get_current_admin)
):
    """Issue #1493 contract alias: POST /api/admin/traffic/kill-switch.

    The real implementation lives at /api/admin/cloud-mesh/kill-switch
    (api.routes.cloud_mesh) — same body shape, same admin gate, same handler."""
    from api.routes.cloud_mesh import CloudNodeTarget as _RealTarget
    from api.routes.cloud_mesh import kill_switch as _real_kill_switch

    return await _real_kill_switch(_RealTarget(target_node=payload.target_node))


@router.get("/api/admin/tenant-limits")
async def list_tenant_limits_contract_alias(
    include_usage: bool = True, admin: dict = Depends(get_current_admin)
):
    """Issue #1493 contract alias: GET /api/admin/tenant-limits.

    Real implementation: /admin-api/tenant-limits (api.routes.tenant_admin)."""
    from api.routes.tenant_admin import list_tenants as _real_list_tenants

    return await _real_list_tenants(include_usage=include_usage)


@router.put("/api/admin/tenant-limits/{tenant_id}")
async def update_tenant_limits_contract_alias(
    tenant_id: str,
    org_name: str | None = None,
    billing_tier: str | None = None,
    requests_per_minute: int | None = None,
    max_tokens_per_day: int | None = None,
    max_concurrent_sessions: int | None = None,
    stripe_customer_id: str | None = None,
    notes: str | None = None,
    admin: dict = Depends(get_current_admin),
):
    """Issue #1493 contract alias: PUT /api/admin/tenant-limits/{tenant_id}.

    Delegates to api.routes.tenant_admin.update_tenant with the identical
    field set (TenantLimitUpdate)."""
    from api.routes.tenant_admin import TenantLimitUpdate as _RealUpdate
    from api.routes.tenant_admin import update_tenant as _real_update_tenant

    payload = _RealUpdate(
        org_name=org_name,
        billing_tier=billing_tier,
        requests_per_minute=requests_per_minute,
        max_tokens_per_day=max_tokens_per_day,
        max_concurrent_sessions=max_concurrent_sessions,
        stripe_customer_id=stripe_customer_id,
        notes=notes,
    )
    return await _real_update_tenant(tenant_id=tenant_id, payload=payload)


# ── AgentSupervisor control (Dynamic Audit A1) ──────────────────────────────
# বাংলা: supervisor-এর stop/health API আগেই ছিল — শুধু HTTP exposure ছিল না।
# এখন admin এজেন্ট থামাতে/দেখতে পারে deploy ছাড়া। start এখানে ইচ্ছাকৃতভাবে নেই:
# start_agent-এর জন্য coro_factory লাগে (HTTP-তে fabricate করা unsafe) — startup
# agents.py-এর boot পথই start-এর SSOT; restart = এই stop + redeploy/boot।


class _SupervisorStopRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128, description="Supervisor agent name")


@router.get("/admin/agents/supervisor/health")
def supervisor_health(_admin: dict = Depends(get_current_admin)):
    """All supervised agents' health (admin-only)."""
    from core.agents.runtime.agent_supervisor import agent_supervisor

    return {"agents": agent_supervisor.get_health()}


@router.post("/admin/agents/supervisor/stop")
async def supervisor_stop(
    payload: _SupervisorStopRequest, _admin: dict = Depends(get_current_admin)
):
    """Stop one supervised agent (admin-only, audited in log). Idempotent:
    not-running agent returns was_running=false instead of erroring."""
    from core.agents.runtime.agent_supervisor import agent_supervisor

    was_running = agent_supervisor.is_agent_running(payload.name)
    if was_running:
        await agent_supervisor.stop_agent(payload.name)
    logger.warning(
        "admin supervisor stop: agent=%s was_running=%s actor=%s",
        payload.name,
        was_running,
        _admin.get("sub"),
    )
    return {
        "status": "success",
        "agent": payload.name,
        "was_running": was_running,
        "running": agent_supervisor.is_agent_running(payload.name),
    }
