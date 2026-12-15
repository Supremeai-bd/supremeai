"""Legacy import alias for :mod:`core.knowledge.memory_vault`."""
# বাংলা মন্তব্য: পুরোনো import path ভাঙা ঠেকাতে thin alias — canonical কোড domain package-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.knowledge.memory_vault")
