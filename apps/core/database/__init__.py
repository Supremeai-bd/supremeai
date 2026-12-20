"""core.database package initialization."""

from __future__ import annotations

import importlib
import sys as _sys
from typing import Any

# Dual-namespace self-alias: `core.database` and `database` must be one package object.
_sys.modules.setdefault("database", _sys.modules[__name__])
_sys.modules.setdefault("core.database", _sys.modules[__name__])



def __getattr__(name: str) -> Any:
    mod = importlib.import_module("core.database.session")
    return getattr(mod, name)


__all__ = ["AsyncSessionLocal", "engine", "get_db_session_context"]
