"""Shared module loader for offline gateway-service tests.

Deep audit 2026-11-28: ``test_web_grounding`` and ``test_url_open`` both load
their service modules by file path (standalone identity, no package parent)
so the tests stay independent of import-order side effects. The helper lives
here once — the anti-duplication guard ignores this fixtures directory, and
new test files must reuse this loader instead of redefining it.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def load_module(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, Path(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
