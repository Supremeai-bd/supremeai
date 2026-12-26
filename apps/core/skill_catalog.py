"""Legacy import alias for :mod:`core.agents.skill_catalog`.

বাংলা মন্তব্য: পুরনো flat import path ভাঙা ঠেকাতে thin alias — canonical কোড core.agents.skill_catalog-এ।
"""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.agents.skill_catalog")
