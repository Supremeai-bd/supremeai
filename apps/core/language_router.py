"""Legacy module alias for core.llm.language_selection."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.llm.language_selection")
