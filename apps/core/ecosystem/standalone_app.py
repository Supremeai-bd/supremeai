"""Standalone ecosystem API server — composition root for the split API (#2078 D1).

বাংলা: এই ফাইল এখন শুধু **composition root** — আগের 1,482 লাইনের মনোলিথ ভেঙে
সিবলিং মডিউলে চলে গেছে (#2078, pure move — কোনো হ্যান্ডলার বদলানো হয়নি):

- ``standalone_models.py`` — 17 request pydantic models
- ``standalone_deps.py``  — env knobs + auth helpers + direct-SQL helpers
- ``standalone_auth.py``  — Auth (7): register / login / me / logout / refresh / list-users / set-role
- ``standalone_public.py`` — Public ecosystem (11): health, capabilities, tasks, resources,
  ecosystem-health, deployments, trace, mcp manifest
- ``standalone_user.py``  — User-authenticated (4): submit task, cancel, SSE events, MCP call
- ``standalone_admin.py`` — Admin registry (17): capabilities / proposals / sources / policies
- ``standalone_admin_gov.py`` — Admin learning & governance (9): learned, opportunities,
  governance, overview

Route parity: same path+method+handler as before (route-table snapshot verified
before→after). The ``sa.*`` facade (models + route functions) is re-exported at
the bottom so ``from ecosystem import standalone_app as sa`` keeps working.
Auth is stdlib-only (PBKDF2 + HMAC-SHA256 JWT). No bcrypt / PyJWT dependency.
"""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

# Ensure backend/ is on sys.path so ``import ecosystem`` works regardless of CWD.
_HERE = Path(__file__).resolve().parent
_BACKEND = _HERE.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from adaptive_engine._store import ensure_columns, get_conn
from ecosystem import (
    get_approval_workflow,
    get_capability_registry,
    get_deployment_tracker,
    get_governance_engine,
    get_health_aggregator,
    get_learning_loop,
    get_mcp_skeleton,
    get_resource_registry,
    get_source_governance,
    get_task_engine,
)
from ecosystem.standalone_admin import router as admin_router
from ecosystem.standalone_admin_gov import router as admin_gov_router
from ecosystem.standalone_auth import router as auth_router
from ecosystem.standalone_deps import _VERSION
from ecosystem.standalone_public import router as public_router
from ecosystem.standalone_user import router as user_router

# ---------------------------------------------------------------------------
# Lifespan — initialize engines + ensure schemas + seed
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Initialize all engine singletons (idempotent CREATE TABLE).
    get_task_engine()
    get_capability_registry()
    get_resource_registry()
    get_approval_workflow()
    get_governance_engine()
    get_health_aggregator()
    get_deployment_tracker()
    get_learning_loop()
    get_source_governance()
    get_mcp_skeleton()

    # Add user_id / user_email columns to ecosystem_tasks (idempotent — §3.3).
    with get_conn() as conn:
        ensure_columns(
            conn,
            "ecosystem_tasks",
            {
                "user_id": "ALTER TABLE ecosystem_tasks ADD COLUMN user_id TEXT",
                "user_email": "ALTER TABLE ecosystem_tasks ADD COLUMN user_email TEXT",
            },
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ecosystem_tasks_user ON ecosystem_tasks(user_id)"
        )
        conn.commit()

    # Multi-user auth tables.
    from ecosystem.users import ensure_users_schema

    ensure_users_schema()

    # Seed demo data (B12 fix — seed now lives in ecosystem/, not backend/scripts/).
    try:
        from ecosystem.seed_ecosystem import (
            seed_capabilities,
            seed_learned,
            seed_opportunities,
            seed_policies,
            seed_proposals,
        )

        seed_capabilities()
        seed_policies()
        seed_learned()
        seed_opportunities()
        seed_proposals()
        print("[ecosystem] seed complete", flush=True)
    except Exception as exc:  # pragma: no cover — defensive
        print(f"[ecosystem] seed failed: {exc}", flush=True)

    yield


# ---------------------------------------------------------------------------
# FastAPI app + middleware
# ---------------------------------------------------------------------------

app = FastAPI(
    title="SupremeAI Ecosystem",
    version=_VERSION,
    description="Standalone ecosystem API — 47 endpoints, multi-user, stdlib auth.",
    lifespan=lifespan,
)

_DEFAULT_ECOSYSTEM_ORIGINS = [
    "https://supremeai.live",
    "https://www.supremeai.live",
    "https://app.supremeai.live",
    "https://supremeai-studio.pages.dev",
    "http://localhost:3000",
    "http://localhost:5173",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:5173",
]
_env_ecosystem_origins = [
    o.strip()
    for o in os.environ.get("ECOSYSTEM_CORS_ORIGINS", os.environ.get("CORS_ORIGINS", "")).split(",")
    if o.strip() and o.strip() != "*"
]
_ALLOWED_ECOSYSTEM_ORIGINS = list(dict.fromkeys(_env_ecosystem_origins + _DEFAULT_ECOSYSTEM_ORIGINS))

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ECOSYSTEM_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Accept",
        "Origin",
        "X-Requested-With",
        "apikey",
        "X-Ecosystem-Token",
    ],
    expose_headers=["X-Request-ID", "X-Correlation-ID", "Content-Length"],
)

# ---------------------------------------------------------------------------
# Routers — registration order = original file order (A -> P -> U -> admin).
# ---------------------------------------------------------------------------

app.include_router(auth_router)
app.include_router(public_router)
app.include_router(user_router)
app.include_router(admin_router)
app.include_router(admin_gov_router)

# ---------------------------------------------------------------------------
# Public surface (``sa.*``) — re-exports: importers of standalone_app keep
# resolving every route function and request model (#2078 acceptance).
# ---------------------------------------------------------------------------
from ecosystem.standalone_admin import (  # noqa: F401 — sa.* public surface
    admin_archive_capability,
    admin_create_capability,
    admin_create_policy,
    admin_create_proposal,
    admin_decide_proposal,
    admin_delete_capability,
    admin_delete_policy,
    admin_discover_source,
    admin_get_source,
    admin_list_decisions,
    admin_list_policies,
    admin_list_proposals,
    admin_list_sources,
    admin_match_policy,
    admin_promote_capability,
    admin_transition_capability,
    admin_transition_source,
)
from ecosystem.standalone_admin_gov import (  # noqa: F401 — sa.* public surface
    admin_advance_opportunity,
    admin_delete_learned,
    admin_governance_budgets,
    admin_governance_decisions,
    admin_list_learned,
    admin_list_opportunities,
    admin_overview,
    admin_prune_learned,
    admin_surface_opportunity,
)
from ecosystem.standalone_auth import (  # noqa: F401 — sa.* public surface
    auth_list_users,
    auth_login,
    auth_logout,
    auth_me,
    auth_refresh,
    auth_register,
    auth_set_role,
)
from ecosystem.standalone_models import (  # noqa: F401 — sa.* public surface
    CapabilityCreateRequest,
    CapabilitySearchRequest,
    LifecycleTransitionRequest,
    LoginRequest,
    McpCallRequest,
    OpportunityAdvanceRequest,
    OpportunityCreateRequest,
    PolicyCreateRequest,
    ProposalCreateRequest,
    ProposalDecisionRequest,
    PruneLearnedRequest,
    RegisterRequest,
    RoleUpdateRequest,
    SourceDiscoverRequest,
    SourceTransitionRequest,
    TaskCancelRequest,
    TaskSubmitRequest,
)
from ecosystem.standalone_public import (  # noqa: F401 — sa.* public surface
    ecosystem_health,
    get_capability,
    get_task,
    health,
    list_capabilities,
    list_deployments,
    list_resources,
    list_tasks,
    mcp_manifest,
    search_capabilities,
    trace_commit,
)
from ecosystem.standalone_user import (  # noqa: F401 — sa.* public surface
    cancel_task,
    mcp_call,
    submit_task,
    task_events,
)

# ---------------------------------------------------------------------------
# Dev runner
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "ecosystem.standalone_app:app",
        host=os.getenv("ECOSYSTEM_BIND_HOST", default="0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        reload=False,
    )
