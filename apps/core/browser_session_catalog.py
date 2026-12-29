"""Compatibility module alias for core.tools.browser.session_catalog."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.tools.browser.session_catalog")
