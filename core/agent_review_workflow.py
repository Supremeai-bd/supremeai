"""Legacy import alias for :mod:`core.agents.runtime.agent_review_workflow`."""
# বাংলা মন্তব্য: পুরোনো import path ভাঙা ঠেকাতে thin alias।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.agents.runtime.agent_review_workflow")
