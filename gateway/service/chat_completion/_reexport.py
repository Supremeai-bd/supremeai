"""Shared dynamic re-export for the E1 in-body import shims (#2081)."""
from __future__ import annotations


def dynamic_attr(module):
    """Return a PEP-562 ``__getattr__`` that reads attributes off ``module``.

    The module *object* is bound once (import time); attribute reads stay
    dynamic, so a monkeypatch placed on the source module is visible through
    every shim — the same call-time behaviour the pre-split single file had.
    """
    def __getattr__(name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        return getattr(module, name)
    return __getattr__
