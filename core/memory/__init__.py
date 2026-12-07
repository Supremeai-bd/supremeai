"""SupremeAI core.memory — auto-RAG memory injection package."""

import sys as _sys

from core.memory.auto_rag_injector import AutoRAGInjector, auto_rag_injector

# Dual-namespace self-alias: `core.memory` and `memory` must be one package object.
_sys.modules.setdefault("memory", _sys.modules[__name__])
_sys.modules.setdefault("core.memory", _sys.modules[__name__])


__all__ = ["AutoRAGInjector", "auto_rag_injector"]
