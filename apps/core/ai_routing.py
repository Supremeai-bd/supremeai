"""Compatibility alias for :mod:`core.routing.ai_routing`."""
# বাংলা মন্তব্য (#2297 R3): canonical routing কোড এখন `core.routing.ai_routing`-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.routing.ai_routing")
