"""core.monitoring package.

Re-exports the metrics collector and budget monitor — since #1087 (ruling 3)
the implementation lives in ``core.monitoring.metrics_collector``; the
``core._monitoring_legacy`` stub remains only as a legacy fallback.
"""
from __future__ import annotations

import sys as _sys
from typing import Any

# Dual-namespace self-alias: `core.monitoring` and `monitoring` must be one package object.
_sys.modules.setdefault("monitoring", _sys.modules[__name__])
_sys.modules.setdefault("core.monitoring", _sys.modules[__name__])


_ml: Any = None


def _load_ml() -> Any:
    global _ml
    if _ml is None:
        import importlib

        try:
            # বাংলা: import_module ব্যবহার বাধ্যতামূলক — `from core.monitoring import
            # metrics_collector` লিখলে প্যাকেজ __getattr__ নিজেই আবার ট্রিগার হয়ে
            # recursion করত (live sim proof 2026-12-02)।
            _ml = importlib.import_module("core.monitoring.request_metrics")
        except ImportError:
            try:
                _ml = importlib.import_module("core._monitoring_legacy")
            except ImportError:
                _ml = None
    return _ml


def __getattr__(name: str) -> Any:
    mod = _load_ml()
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    mod = _load_ml()
    return list(mod.__dict__.keys()) if mod is not None else []
