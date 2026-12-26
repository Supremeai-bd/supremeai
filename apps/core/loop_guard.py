"""Legacy import alias for :mod:`core.agents.runtime.loop_guard`.

বাংলা মন্তব্য: পুরনো flat import path ভাঙা ঠেকাতে thin alias — canonical কোড core.agents.runtime.loop_guard-এ।
"""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.agents.runtime.loop_guard")
