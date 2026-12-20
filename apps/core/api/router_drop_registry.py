"""Router drop-budget tracking for /health visibility (extracted from core.api.routers)."""

from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI

from core.monitoring.logging_config import logger


def record_router_drops(app: FastAPI) -> dict[str, Any]:
    """Compute and attach `app.state.router_drops`, logging if drop tolerance is exceeded."""
    try:
        tolerance = int(os.getenv("ROUTER_DROP_TOLERANCE", "0"))
    except ValueError:
        tolerance = 0
    failures = app.state.router_registration["failures"]
    dropped = len(failures)
    drops = {
        "dropped": dropped,
        "tolerance": tolerance,
        "degraded": dropped > tolerance,
        "modules": [f["module"] for f in failures],
    }
    app.state.router_drops = drops
    if drops["degraded"]:
        logger.error(
            f"Router drop budget exceeded: {dropped} router(s) failed to import/mount "
            f"(ROUTER_DROP_TOLERANCE={tolerance}) — /health will report degraded."
        )
    return drops
