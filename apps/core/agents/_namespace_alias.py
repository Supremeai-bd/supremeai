"""Dual-namespace self-alias helper for agent modules.

Agent modules are imported both as ``core.agents.<mod>`` and as bare
``agents.<mod>`` (dual test/runtime roots). ``install_dual_namespace_alias``
registers the current module object under both names so identity —
``isinstance`` checks, monkeypatching, class singletons — holds across
namespaces. Single source for the block that used to be copy-pasted into
every agent module (see duplicate-regression guard).
"""

import sys as _sys


def install_dual_namespace_alias(module_name: str, leaf: str) -> None:
    """Alias ``module_name`` as both ``agents.<leaf>`` and ``core.agents.<leaf>``."""
    module = _sys.modules[module_name]
    _sys.modules.setdefault(f"agents.{leaf}", module)
    _sys.modules.setdefault(f"core.agents.{leaf}", module)
    parent_pkg = _sys.modules.get("agents") or _sys.modules.get("core.agents")
    if parent_pkg is not None:
        _sys.modules.setdefault("agents", parent_pkg)
        _sys.modules.setdefault("core.agents", parent_pkg)
