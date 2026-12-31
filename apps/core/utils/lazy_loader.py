"""Lazy Loader Utility — Dynamically load heavy Python packages on-demand.

বাংলা: লেজি লোডার ইউটিলিটি — ভারী পাইথন প্যাকেজসমূহ (যেমন PyTorch, ChromaDB, Sentence-Transformers)
প্রারম্ভে লোড না করে অন-ডিমান্ড প্রয়োজনকালে লোড করে মেমরি ও স্টার্টআপ টাইম বাঁচায়।
"""

import importlib
import sys as _sys
from typing import Any

# বাংলা (#3244): flat `core.` নেমস্পেস — ডকার-ইমেজে `apps` প্যাকেজ নেই, `apps.core.…` প্রোডাকশনে ভাঙে।
# বাংলা মন্তব্য: relative import ব্যবহার করলে flat Docker (/app/core) ও repo-root (apps.core) দুই লেআউটেই কাজ করে।
from ..monitoring.logging_config import logger

# Dual-namespace self-alias: `core.<mod>` and `<mod>` must be one module object.
_sys.modules.setdefault("utils.lazy_loader", _sys.modules[__name__])
_sys.modules.setdefault("core.utils.lazy_loader", _sys.modules[__name__])
_parent_pkg = _sys.modules.get("utils") or _sys.modules.get("core.utils")
if _parent_pkg is not None:
    _sys.modules.setdefault("utils", _parent_pkg)
    _sys.modules.setdefault("core.utils", _parent_pkg)



def lazy_import(module_name: str, package_hint: str | None = None) -> Any:
    """Dynamically import a module when required.

    Args:
        module_name: The module dot-path to import (e.g. 'chromadb', 'sentence_transformers').
        package_hint: Optional poetry group hint if module is missing.

    Returns:
        The imported module object.

    Raises:
        RuntimeError: If the module cannot be imported.
    """
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        hint = (
            f" Please install it via 'poetry install --with {package_hint}'."
            if package_hint
            else ""
        )
        logger.warning(
            f"⚠️ [LazyLoader] Optional package '{module_name}' is not available in light mode.{hint}"
        )
        raise RuntimeError(
            f"Package '{module_name}' is required for this feature but not installed.{hint}"
        ) from exc
