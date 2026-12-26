"""Legacy import alias for :mod:`core.knowledge.context_compaction`.

বাংলা মন্তব্য: পুরনো flat import path ভাঙা ঠেকাতে thin alias — canonical কোড core.knowledge.context_compaction-এ।
"""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.knowledge.context_compaction")
