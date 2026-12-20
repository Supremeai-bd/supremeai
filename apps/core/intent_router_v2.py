"""Compatibility alias for :mod:`core.routing.intent_router_v2`."""
# বাংলা মন্তব্য (#2297 R3): canonical routing কোড এখন `core.routing.intent_router_v2`-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.routing.intent_router_v2")
