"""Compatibility alias for :mod:`core.routing.dag_planner`."""
# বাংলা মন্তব্য (#2297 R3): canonical routing কোড এখন `core.routing.dag_planner`-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.routing.dag_planner")
