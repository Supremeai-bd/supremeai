"""Compatibility alias for :mod:`core.routing.task_router`."""
# বাংলা মন্তব্য (#2297 R3): canonical routing কোড এখন `core.routing.task_router`-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.routing.task_router")
