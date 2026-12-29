"""Compatibility module alias for core.tools.browser.compat_store."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.tools.browser.compat_store")
