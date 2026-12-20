#
# Dual-namespace self-alias: `core.tools.devops` and `tools.devops` must be one package object.
import sys as _sys

_sys.modules.setdefault("tools.devops", _sys.modules[__name__])
_sys.modules.setdefault("core.tools.devops", _sys.modules[__name__])
_parent_pkg = _sys.modules.get("tools") or _sys.modules.get("core.tools")
if _parent_pkg is not None:
    _sys.modules.setdefault("tools", _parent_pkg)
    _sys.modules.setdefault("core.tools", _parent_pkg)
