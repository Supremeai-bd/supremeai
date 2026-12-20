import sys as _sys

from .lazy_loader import (
    lazy_import as lazy_import,  # Fixed import path - using relative import
)

# Dual-namespace self-alias: `core.utils` and `utils` must be one package object.
_sys.modules.setdefault("utils", _sys.modules[__name__])
_sys.modules.setdefault("core.utils", _sys.modules[__name__])

