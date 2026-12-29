"""Compatibility module alias for core.tools.browser.session_vault."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.tools.browser.session_vault")
