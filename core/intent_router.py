"""Compatibility alias for :mod:`core.routing.intent_router`."""
# বাংলা মন্তব্য (#2297 R3): canonical routing কোড এখন `core.routing.intent_router`-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.routing.intent_router")
