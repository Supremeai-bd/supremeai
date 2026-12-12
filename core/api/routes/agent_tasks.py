import hashlib
import threading
import uuid
from collections import OrderedDict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from api.dependencies import get_current_user_token
from brain.model_router import ModelRouter
from core.agents.framework.agent_departments import AgentDepartment
from core.generation_monitor import GenerationMonitor
from core.monitoring.logging_config import logger
from core.zero_cost_architecture.swarm_orchestrator_integration import ZeroCostSwarmOrchestrator

agent_router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agents"],
    dependencies=[Depends(get_current_user_token)],
)

# FIX (AUDIT-WIRE-1): রেজিস্ট্রির register_router() সবসময় module-এর 'router'
# attribute খোঁজে — এই ফাইল শুধু 'agent_router' এক্সপোর্ট করত বলে ALL_ROUTERS-এ
# যোগ করলেও এটি silently no-op হত। ক্যানোনিকাল alias যোগ করা হলো।
router = agent_router

model_router = ModelRouter()
agent_department = AgentDepartment(model_router)
monitor = GenerationMonitor()


class SwarmExecuteRequest(BaseModel):
    task: str
    session_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="before")
    @classmethod
    def _reject_caller_identity(cls, data: Any) -> Any:
        # বাংলা মন্তব্য (#2163): user/tenant কেবল যাচাইকৃত JWT থেকে আসে — body-তে
        # user_id/tenant_id পাঠালে চুপচাপ উপেক্ষা নয়, স্পষ্ট 422 (spoof-চেষ্টা দৃশ্যমান)।
        if isinstance(data, dict):
            supplied = sorted(k for k in ("user_id", "tenant_id") if k in data)
            if supplied:
                raise ValueError(
                    f"{', '.join(supplied)} must not be supplied; identity is derived "
                    "from the authenticated token"
                )
        return data


# বাংলা মন্তব্য (#2163): session ownership — প্রথম যে principal একটি session_id
# ব্যবহার করে, session তার; অন্য principal একই id দিলে 403। process-local ও
# bounded (LRU)। multi-instance-এ নিচের owner-scoped key-ও downstream-এ
# আলাদা রাখে, তাই দুই user-এর একই id কখনো এক session হয় না।
_SESSION_OWNERS_MAX = 10_000
_session_owners: OrderedDict[str, str] = OrderedDict()
_session_lock = threading.Lock()


def _principal_subject(principal: dict) -> str:
    sub = principal.get("sub") if isinstance(principal, dict) else None
    if not isinstance(sub, str) or not sub.strip():
        raise HTTPException(status_code=401, detail="Authenticated subject required")
    return sub.strip()


def _bind_session(owner: str, session_id: str | None) -> tuple[str, str]:
    """(public session_id, owner-scoped session key) ফেরত দেয়; অন্যের session হলে 403।"""
    sid = session_id or str(uuid.uuid4())
    with _session_lock:
        current = _session_owners.get(sid)
        if current is not None and current != owner:
            raise HTTPException(status_code=403, detail="Session belongs to another principal")
        _session_owners[sid] = owner
        _session_owners.move_to_end(sid)
        while len(_session_owners) > _SESSION_OWNERS_MAX:
            _session_owners.popitem(last=False)
    scope = hashlib.sha256(owner.encode()).hexdigest()[:16]
    return sid, f"{scope}:{sid}"


def _correlation_id(request: Request) -> str:
    """Issue #685: the id assigned by SupremeContext/RequestContext middleware."""
    return getattr(request.state, "correlation_id", "") or ""


@agent_router.get("/roles")
async def list_agent_roles():
    return {"roles": agent_department.list_roles()}


@agent_router.get("/monitor/latency")
async def agent_latency_summary():
    summary = monitor.latency_summary()
    return JSONResponse(content=summary)


@agent_router.post("/swarm/execute")
async def execute_swarm(
    request: Request,
    body: SwarmExecuteRequest,
    principal: dict = Depends(get_current_user_token),
):
    """
    Executes the multi-agent swarm logic (Architecture -> Code -> QA)
    and returns the final workspace state.
    """
    # বাংলা মন্তব্য (#2163): user = JWT `sub` (এই codebase-এ tenant_id == sub,
    # get_tenant_db-এর মতো) — এটাই swarm skill-গুলোর `user_id=` হয়ে LLM gateway-তে
    # tenant-aware InferenceContext/CostGuard attribution পায়।
    owner = _principal_subject(principal)
    session_id, session_key = _bind_session(owner, body.session_id)
    # Issue #685 (Domain 15): high-traffic router correlation logging.
    logger.info(
        "[agents.swarm_execute] session_id=%s correlation_id=%s",
        session_id,
        _correlation_id(request),
    )
    # Issue #1816 fix: the adapter's real signature is
    # ZeroCostSwarmOrchestrator(config: ZeroCostConfig | None = None) — the old
    # user_id/session_id/task_prompt kwargs raised TypeError before anything
    # ran, and it exposes execute_task()/execute_batch() (no execute()). The
    # ExecutionResult carries .workspace (SharedWorkspace) whose payload lives
    # in .work_product — there are no generated_code/architecture_design
    # attributes on the model.
    orchestrator = ZeroCostSwarmOrchestrator()
    result = await orchestrator.execute_task(body.task, owner, session_id=session_key)
    workspace = result.workspace

    return {
        "status": result.status or "completed",
        "session_id": session_id,
        "task_id": result.task_id,
        "results": {
            "task_id": result.task_id,
            "passed_qa": workspace.test_results.get("passed", False),
            "feedback": workspace.test_results.get("feedback", ""),
            "generated_code": workspace.work_product.get(
                "generated_code", workspace.work_product.get("code")
            ),
            "architecture": workspace.work_product.get(
                "architecture", workspace.work_product.get("architecture_design")
            ),
            "work_product": workspace.work_product,
            "errors": result.errors or workspace.errors,
        },
    }
