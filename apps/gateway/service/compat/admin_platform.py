"""admin platform controls.

Platform-level switches and their read-backs: feature flags, Infisical vault keys and sync,
operational configs, the API-key vault status, web-learning policy, AI routing and the model
policy view. Core-only surfaces return an honest 503 via _core when core is absent.

বাংলা: প্ল্যাটফর্ম-লেভেল কন্ট্রোল; core না থাকলে জাল ডেটা নয়, সৎ ৫০৩ (_core দিয়ে)।

10 routes, moved verbatim out of frontend_compat.py (#2079).

Patched globals this module reads, resolved in admin_platform.py via the facade at call time:

    _fc._not_on_this_service
    _fc.require_github_admin

Owned here, re-exported by the facade: _core.
"""


from __future__ import annotations

import importlib
import logging
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from .seam import fc as _fc

router = APIRouter()


@router.get("/api/admin/feature-flags", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_feature_flags():
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    config, _, _ = await studio_data.platform_state()
    return {"flags": config["featureFlags"]}


@router.post("/api/admin/feature-flags", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_feature_flags_set(request: Request):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    body = await request.json()
    config = await studio_data.change_platform(flag=body)
    return {"flags": config["featureFlags"]}


@router.get("/api/admin/infisical/vault-keys", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_vault_keys():
    raise _fc._not_on_this_service("Vault key listing (runs on the edge gateway)")


@router.post("/api/admin/infisical/sync", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_infisical_sync():
    raise _fc._not_on_this_service("Vault sync (runs on the edge gateway)")


def _core(module: str) -> Any:
    try:  # core-only admin surface: gateway ইমেজে core নেই → সৎ 503, ModuleNotFoundError-500 নয়
        return importlib.import_module(module)
    except ImportError:
        raise HTTPException(status_code=503, detail="This admin surface needs the core service; unavailable on the gateway.")


# ── Phase 3: Operational Config admin endpoints (SSOT read/write) ─────────
@router.get("/api/admin/operational-configs", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_operational_configs():
    """Read the full operational-config SSOT (timeouts/ttl/schedules/retry)."""
    return {"configs": _core("core.configuration.operational_configs").all_configs()}


@router.post("/api/admin/operational-configs/set", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_operational_config_set(request: Request):
    """Update one operational-config value (admin-only, validated)."""
    body = await request.json()
    category = body.get("category")
    key = body.get("key")
    value = body.get("value")
    ops = _core("core.configuration.operational_configs")
    try:
        # বাংলা মন্তব্য: category/key যাচাই + টাইপ-সঠিক মান (bool/ঋণাত্মক/int-key-এ ভগ্নাংশ → 422)।
        coerced = ops.coerce_override(str(category), str(key), value)
    except ValueError as exc:
        # বাংলা মন্তব্য: override validation-এর আসল বার্তা লগে; body-তে ফিক্সড contract (CWE-209, issue #1840)।
        logging.getLogger("supremeai.gateway.compat").warning("ops override rejected: %s", exc)
        raise HTTPException(status_code=422, detail="Invalid operational config override")
    # বাংলা (Dynamic Audit crack 1b): SSOT JSON-এ persist (রিস্টার্ট/অন্য প্রসেসেও
    # টেকে) + এই প্রসেসের env override (তাৎক্ষণিক read-পথের জন্য)।
    ops.set_config_override(str(category), str(key), coerced)
    os.environ[f"OPS_{str(key).upper()}"] = str(coerced)
    return {"category": category, "key": key, "value": ops.get_config(category, key), "updated": True}


@router.get("/api/admin/api-key-vault/status", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_api_key_vault_status():
    """Vault health — which providers have keys (no secrets, fail-closed)."""
    return {"status": _core("core.security.api_key_vault").get_vault().status()}


@router.get("/api/admin/web-learning-policy", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_web_learning_policy():
    """Web-learning allow/blocklist SSOT (patterns, no secrets)."""
    pol = _core("core.web_learning_policy").get_policy()
    return {"allow": pol.allow, "block": pol.block, "strict": pol.strict}


@router.get("/api/admin/ai-routing", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_ai_routing():
    """AI routing SSOT — task → provider/model/fallback."""
    rt = _core("core.routing.ai_routing")
    return {"tasks": (tasks := rt.list_tasks()), "routing": [rt.route(t).to_dict() for t in tasks]}


@router.get("/api/admin/models/policy", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_models_policy():
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    config, _, _ = await studio_data.platform_state()
    return {"policy": config["modelPolicies"], "status": "ok"}
