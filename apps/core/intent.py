"""Legacy module alias for core.llm.intent_classification."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.llm.intent_classification")
