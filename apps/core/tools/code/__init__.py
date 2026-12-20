#
# Dual-namespace self-alias: `core.tools.code` and `tools.code` must be one package object.
import sys as _sys

_sys.modules.setdefault("tools.code", _sys.modules[__name__])
_sys.modules.setdefault("core.tools.code", _sys.modules[__name__])
_parent_pkg = _sys.modules.get("tools") or _sys.modules.get("core.tools")
if _parent_pkg is not None:
    _sys.modules.setdefault("tools", _parent_pkg)
    _sys.modules.setdefault("core.tools", _parent_pkg)
