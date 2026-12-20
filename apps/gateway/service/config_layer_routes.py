"""L1-L4 dynamic configuration control plane (/api/v1/config/layers) — moved out of gateway/service/app.py, behaviour unchanged (seam contract: route_seam)."""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

from .route_seam import seam as _seam

logger = logging.getLogger("supremeai.gateway")
router = APIRouter()


# ── L1-L4 Dynamic Configuration Control Plane (Wave 6 §6.1) ──
# বাংলা মন্তব্য: অপারেটর-অথেনটিকেটেড ও এলাওলিস্ট-সুরক্ষিত L1-L4 ডাইনামিক কনফিগারেশন স্ট্যাক
_L3_DYNAMIC_OVERRIDES: dict[str, Any] = {}
ALLOWED_DYNAMIC_CONFIG_KEYS: frozenset[str] = frozenset(
    {
        "max_context_tokens",
        "request_timeout_seconds",
        "default_model",
        "rate_limit_per_minute",
        "SUPREMEAI_AGENT_TOOLS",
        "SUPREMEAI_TOOL_FLEET",
        "SUPREMEAI_MEMORY_GRAPH",
    }
)


class LayerOverrideRequest(BaseModel):
    key: str
    value: Any


def _assert_config_layer_operator(request: Request, x_admin_key: Optional[str]) -> None:
    import hmac

    token = _seam("_extract_token")(request, x_admin_key)
    if token:
        if _seam("SUPERADMIN_KEY") and hmac.compare_digest(token, _seam("SUPERADMIN_KEY")):
            return
        if any(hmac.compare_digest(token, k) for k in (_seam("OPERATOR_KEYS") or ()) if k):
            return
    if _seam("_require_operator_key")(request, x_admin_key) or _seam("_is_admin_principal")(request, x_admin_key):
        return
    raise HTTPException(
        status_code=403, detail="Operator or superadmin authorization required"
    )


@router.get("/api/v1/config/layers")
async def get_config_layers(
    request: Request,
    x_admin_key: Optional[str] = Header(None, alias="X-Admin-Key"),
) -> dict[str, Any]:
    """Retrieve the 4-layer dynamic configuration stack (Operator-only)."""
    _assert_config_layer_operator(request, x_admin_key)
    l1_defaults: dict[str, Any] = {
        "max_context_tokens": 16384,
        "request_timeout_seconds": 60,
        "default_model": "deepseek-r1",
        "rate_limit_per_minute": 120,
    }
    l2_env: dict[str, Any] = {
        "SUPREMEAI_AGENT_TOOLS": os.getenv("SUPREMEAI_AGENT_TOOLS", "false"),
        "SUPREMEAI_TOOL_FLEET": os.getenv("SUPREMEAI_TOOL_FLEET", "false"),
        "SUPREMEAI_MEMORY_GRAPH": os.getenv("SUPREMEAI_MEMORY_GRAPH", "true"),
        "ENVIRONMENT": os.getenv("ENV", "production"),
    }
    l3_overrides = dict(_L3_DYNAMIC_OVERRIDES)
    l4_effective = {**l1_defaults, **l2_env, **l3_overrides}

    return {
        "status": "ok",
        "allowed_keys": sorted(ALLOWED_DYNAMIC_CONFIG_KEYS),
        "layers": {
            "L1_defaults": l1_defaults,
            "L2_environment": l2_env,
            "L3_dynamic_overrides": l3_overrides,
            "L4_effective": l4_effective,
        },
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


@router.post("/api/v1/config/layers")
async def update_config_layer(
    req: LayerOverrideRequest,
    request: Request,
    x_admin_key: Optional[str] = Header(None, alias="X-Admin-Key"),
) -> dict[str, Any]:
    """Apply an L3 dynamic configuration override in-flight (Operator-only, allowlisted)."""
    _assert_config_layer_operator(request, x_admin_key)
    clean_key = (req.key or "").strip()
    if not clean_key:
        raise HTTPException(status_code=400, detail="Configuration key is required")
    if clean_key not in ALLOWED_DYNAMIC_CONFIG_KEYS:
        # বাংলা মন্তব্য (#1840): ব্যবহারকারী-প্রভাবিত key echo response-body থেকে বন্ধ —
        # ফিক্সড contract বার্তা; চেষ্টা-করা key শুধু লগে (CWE-209 মতবাদ)
        logger.info(f"[config_layers] rejected dynamic config key: {clean_key}")
        raise HTTPException(
            status_code=400,
            detail="Configuration key is not in the allowed dynamic override list",
        )
    if not isinstance(req.value, (str, int, float, bool)):
        raise HTTPException(status_code=400, detail="Override value must be a scalar primitive")
    _L3_DYNAMIC_OVERRIDES[clean_key] = req.value
    logger.info(f"[config_layers] operator L3 override set: {clean_key}")
    return {"status": "ok", "key": clean_key, "value": req.value}


@router.delete("/api/v1/config/layers/{key}")
async def rollback_config_layer(
    key: str,
    request: Request,
    x_admin_key: Optional[str] = Header(None, alias="X-Admin-Key"),
) -> dict[str, Any]:
    """1-click rollback of an L3 dynamic override back to L2/L1 defaults (Operator-only)."""
    _assert_config_layer_operator(request, x_admin_key)
    removed = key in _L3_DYNAMIC_OVERRIDES
    _L3_DYNAMIC_OVERRIDES.pop(key, None)
    logger.info(f"[config_layers] operator L3 override rolled back: {key} (existed={removed})")
    return {"status": "ok", "key": key, "rolled_back": removed}
