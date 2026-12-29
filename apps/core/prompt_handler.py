"""Legacy module alias for core.llm.prompt_utils."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.llm.prompt_utils")
