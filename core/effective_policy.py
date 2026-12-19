"""Legacy import alias for :mod:`core.policy.effective_policy`."""
# বাংলা মন্তব্য: পুরোনো import path ভাঙা ঠেকাতে thin alias — canonical কোড domain package-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.policy.effective_policy")
