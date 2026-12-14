"""Legacy import alias for :mod:`core.routing.capability_activation`."""
# বাংলা মন্তব্য: পুরোনো import path ভাঙা ঠেকাতে thin alias।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.routing.capability_activation")
