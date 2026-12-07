"""core.runs package — durable long-task execution (StateGraph runs, SSE, checkpointing)."""

import sys as _sys

# Dual-namespace self-alias: `core.runs` and `runs` must be one package object.
_sys.modules.setdefault("runs", _sys.modules[__name__])
_sys.modules.setdefault("core.runs", _sys.modules[__name__])
