"""Legacy import alias for :mod:`core.policy.capability_seam`.

বাংলা মন্তব্য: পুরনো flat import path ভাঙা ঠেকাতে thin alias — canonical কোড core.policy.capability_seam-এ।
"""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.policy.capability_seam")
