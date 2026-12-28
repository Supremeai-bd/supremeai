"""core.services package.

Provides backward-compatible attribute access to singletons in core.service_container
(e.g. `services.parallel_router`, `services.redis_queue`, `services.global_http_client`).
"""
from __future__ import annotations

import sys
from typing import Any

from core import service_container as _sc

# বাংলা মন্তব্য (audit 2026-12-28 wildcard elimination): the former
# `from core.service_container import *` is removed. Attribute access
# delegates to _sc through __getattr__ below, so `core.services.<name>`
# and `from core.services import <name>` keep resolving (singletons,
# factories, submodules) without polluting this namespace. The wildcard
# ratchet (config/wildcard_import_baseline.json) now floors this file at 0.

# Dual-namespace self-alias: `core.services` and `services` must be one package object.
sys.modules.setdefault("services", sys.modules[__name__])
sys.modules.setdefault("core.services", sys.modules[__name__])



def __getattr__(name: str) -> Any:
    return getattr(_sc, name)


def __setattr__(name: str, value: Any) -> None:
    setattr(_sc, name, value)
