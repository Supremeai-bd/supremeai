"""Compatibility alias for :mod:`core.routing.kaggle_orchestrator`."""
# বাংলা মন্তব্য (#2297 R3): canonical routing কোড এখন `core.routing.kaggle_orchestrator`-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.routing.kaggle_orchestrator")
