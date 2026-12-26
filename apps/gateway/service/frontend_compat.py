"""Frontend compatibility router: implements endpoints expected by supremeai-frontend.

These keep the admin dashboard fully functional against the gateway backend
instead of 404. Implementations are minimal but real (in-memory stores + live
health/config/mcp data). Replace in-memory stores with persistent backends
when available.

B2 #2079 — this module is now a **facade** over ``gateway/service/compat/*``:
the 102 routes moved verbatim into eleven domain modules, which are imported
here in their original order and transplanted onto ``router`` **as the same
route objects**. So ``router.routes`` is byte-identical to before the split
(paths, methods, dependencies, endpoint identity), and the 8 importers plus the
guard tests need no change.

বাংলা মন্তব্য (seam চুক্তি): ফ্যাসাডই এখনো **একমাত্র** রক্ষিত global-এর ঘর —
``_pending_hitl``, ``_hitl_subscribers``, ``_gh``, ``_SUPERADMIN_KEY``,
``_verify_admin_token``, ``require_github_admin``, ``_require_uid``, ``storage`` …।
domain মডিউলগুলো এগুলো প্রতিটি পড়ায় ``compat/seam.py``-র lazy ``_fc`` proxy দিয়ে
**call-time**-এ এখান থেকেই পড়ে; তাই ``monkeypatch.setattr(frontend_compat, …)``
(Build-এর HITL/admin-guard/user-store টেস্ট) আগের মতোই কাজ করে।
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse

router = APIRouter()


try:
    from . import storage
except ImportError:
    try:
        from gateway.service import storage  # type: ignore[no-redef]
    except ImportError:
        import storage  # type: ignore[no-redef]

try:
    from .auth_identity import resolve_user_id
except ImportError:
    try:
        from gateway.service.auth_identity import (
            resolve_user_id,  # type: ignore[no-redef]
        )
    except ImportError:
        from service.auth_identity import resolve_user_id  # type: ignore[no-redef]


def _user_store_call(operation, *args):
    """Translate durable-store failures without leaking database details."""
    try:
        return operation(*args)
    except storage.UserStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail="User store unavailable") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail="User store record unavailable") from exc

# ---- in-memory stores (legacy fallback references) ----
_customers: dict[str, dict[str, Any]] = {}
_knowledge: dict[str, dict[str, Any]] = {}
_webhooks: dict[str, dict[str, Any]] = {}
_api_keys: dict[str, dict[str, Any]] = {}
_projects: dict[str, dict[str, Any]] = {}

# ---- HITL and GitHub orchestration stores ----
_pending_hitl: dict[str, dict[str, Any]] = {}
_hitl_subscribers: set[asyncio.Queue] = set()
_hitl_sse_tickets: dict[str, float] = {}

_GH_TOKEN = (
    os.getenv("GITHUB_TOKEN")
    or os.getenv("GH_TOKEN")
    or os.getenv("GITHUB_PAT_ADMIN")
    or os.getenv("SUPREMEAI_GITHUB_TOKEN")
    or ""
)
_GH_REPO = (
    os.getenv("GITHUB_REPOSITORY")
    or os.getenv("GITHUB_REPO")
    or os.getenv("GH_REPO")
    or "Supremeai-bd/supremeai"
)


def _gh(method: str, path: str, body: Any = None) -> tuple[int, Any]:
    url = f"https://api.github.com{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/vnd.github+json")
    if _GH_TOKEN:
        req.add_header("Authorization", f"Bearer {_GH_TOKEN}")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode() if e.fp else ""
        try:
            return e.code, json.loads(raw) if raw else {"error": raw}
        except Exception:
            return e.code, {"error": raw}
    except Exception as e:
        return 502, {"error": str(e)}


# ---- Admin (superuser) authorization guard ---------------------------------
# The GitHub orchestration routes below mutate production repository state
# (approve/merge PRs, rerun/cancel/dispatch workflows). They MUST fail closed:
# an ordinary client API key, a guest token, or a standard-quota ``sk-supreme-``
# key is rejected. Access requires EITHER the dedicated superadmin key OR an
# admin-scoped signed token (``client == 'studio-admin'`` / ``quota ==
# 'unlimited'``) OR a valid admin JWT.
_SUPERADMIN_KEY = (
    os.getenv("SUPREMEAI_SUPERADMIN_KEY")
    or os.getenv("MCP_SUPERADMIN_KEY")
    or ""
).strip()


def _extract_bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-supremeai-key", "").strip()


def _verify_admin_token(token: str) -> bool:
    """Validate admin authorization via admin_auth.is_admin_token."""
    try:
        from gateway.service.admin_auth import is_admin_token
    except ImportError:
        try:
            from service.admin_auth import is_admin_token  # type: ignore[no-redef]
        except ImportError:
            is_admin_token = None  # type: ignore[assignment]
    return bool(is_admin_token and is_admin_token(token))


async def require_github_admin(
    request: Request,
    x_superadmin_key: Optional[str] = Header(None, alias="X-Superadmin-Key"),
) -> None:
    """Fail-closed admin dependency for GitHub orchestration routes."""
    import hmac as _hmac

    if (
        _SUPERADMIN_KEY
        and x_superadmin_key
        and _hmac.compare_digest(x_superadmin_key, _SUPERADMIN_KEY)
    ):
        return
    if _verify_admin_token(_extract_bearer(request)):
        return
    raise HTTPException(
        status_code=403,
        detail="Admin (superuser) authorization required for GitHub orchestration",
    )


def _ok(payload: Any = None, status: int = 200) -> JSONResponse:
    if payload is None:
        payload = {"status": "ok"}
    return JSONResponse(status_code=status, content=payload)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _require_uid(request: Request) -> str:
    return resolve_user_id(request, require_registered=False)


from .compat import (  # domain modules, imported for their route objects
    account,
    admin_console,
    admin_platform,
    chat,
    control_plane,
    customers,
    github,
    hitl,
    mcp_gateway,
    platform,
    workspace,
)
from .compat.account import (  # noqa: F401 — facade re-export
    _projects_store,
    fe_mock,
    fe_projects_create,
    fe_projects_delete,
    fe_projects_list,
    fe_verify_2fa,
)
from .compat.admin_console import (  # noqa: F401 — facade re-export
    fe_admin_audit,
    fe_admin_auth_verify,
    fe_admin_block_ip,
    fe_admin_config,
    fe_admin_overview,
    fe_admin_providers,
    fe_admin_providers_create,
    fe_admin_providers_priority,
    fe_admin_providers_probe,
    fe_admin_providers_probe_all,
    fe_admin_queue,
    fe_admin_queue_clear,
    fe_admin_queue_flush,
    fe_admin_security,
    fe_admin_swarm,
)
from .compat.admin_platform import (  # noqa: F401 — facade re-export
    _core,
    fe_admin_ai_routing,
    fe_admin_api_key_vault_status,
    fe_admin_feature_flags,
    fe_admin_feature_flags_set,
    fe_admin_infisical_sync,
    fe_admin_models_policy,
    fe_admin_operational_config_set,
    fe_admin_operational_configs,
    fe_admin_vault_keys,
    fe_admin_web_learning_policy,
)
from .compat.chat import (  # noqa: F401 — facade re-export
    fe_chat,
    fe_chat_title,
)
from .compat.control_plane import (  # noqa: F401 — facade re-export
    _DEFAULT_SAFETY_MODE,
    _SAFETY_MODES,
    _get_safety_mode,
    _set_safety_mode,
    cp_hitl,
    cp_hitl_resolve,
    cp_overview,
    cp_safety_mode,
    cp_safety_mode_set,
)
from .compat.customers import (  # noqa: F401 — facade re-export
    fe_admin_customers_create,
    fe_admin_customers_list,
    fe_customer_create,
    fe_customer_delete,
    fe_customer_get,
    fe_customer_put,
    fe_customer_update,
    fe_customers_list,
)
from .compat.github import (  # noqa: F401 — facade re-export
    gh_approve,
    gh_cancel,
    gh_dispatch,
    gh_merge,
    gh_pulls,
    gh_rerun,
    gh_runs,
)
from .compat.hitl import (  # noqa: F401 — facade re-export
    HitlRegisterPayload,
    _broadcast_hitl,
    _decide_github_deployment,
    _fetch_pending_environment_ids,
    _resolve_hitl,
    _submit_github_pr_review,
    fe_hitl_approve,
    fe_hitl_pending,
    fe_hitl_register,
    fe_hitl_reject,
    fe_hitl_sse_ticket,
    fe_stream_hitl,
)
from .compat.mcp_gateway import (  # noqa: F401 — facade re-export
    _mcp_clients,
    _mcp_tenants,
    fe_mcp_clients_create,
    fe_mcp_clients_delete,
    fe_mcp_clients_list,
    fe_mcp_clients_rotate,
    fe_mcp_gateway,
    fe_mcp_slug_claim,
)
from .compat.platform import (  # noqa: F401 — facade re-export
    fe_health,
    fe_mcp_reboot,
    fe_mcp_reboot_all,
    fe_platform_config,
)
from .compat.workspace import (  # noqa: F401 — facade re-export
    _not_on_this_service,
    fe_agent_swarm_stream,
    fe_apikey_create,
    fe_apikey_delete,
    fe_apikey_probe,
    fe_apikey_revoke,
    fe_apikey_update,
    fe_apikeys_list,
    fe_ask_scribe,
    fe_avatar_analyze,
    fe_billing_add_funds,
    fe_billing_history,
    fe_billing_summary,
    fe_billing_wallet,
    fe_browser_action,
    fe_browser_pause,
    fe_browser_proxy,
    fe_browser_delete_session,
    fe_browser_list_sessions,
    fe_browser_resume,
    fe_browser_session,
    fe_graph_path,
    fe_graph_skills,
    fe_knowledge_add,
    fe_knowledge_delete,
    fe_knowledge_list,
    fe_knowledge_seed,
    fe_llm_latency,
    fe_research_deep,
    fe_research_get,
    fe_research_history,
    fe_share_generate,
    fe_share_get,
    fe_terminal,
    fe_webhook_create,
    fe_webhook_delete,
    fe_webhook_test,
    fe_webhooks_list,
)

# বাংলা মন্তব্য: speech রুটগুলো #1919 থেকেই \`frontend_compat_speech\`-এ;
# ওই মডিউল সরাসরি import করে route object-ই transplant করা হয় (একই ক্রম),
# আর #2074-এর চুক্তি মেনে নামগুলো ফ্যাসাডেও re-export করা থাকে।
from .frontend_compat_speech import (  # noqa: F401 — facade re-export
    fe_transcribe,
    fe_tts_edge,
)

# বাংলা মন্তব্য: route object-গুলো **মূল ক্রমেই** এখানে transplant হয় —
# include_router() (fastapi ≥0.141) lazy marker যোগ করে, তাই ordered
# route-table অপরিবর্তিত রাখতে সরাসরি references বসানো হয়।
for _domain in (
    hitl, platform, chat, customers, workspace, admin_console,
    mcp_gateway, admin_platform, control_plane, account, github,
):
    router.routes.extend(_domain.router.routes)
del _domain
