"""Legacy import alias for :mod:`core.knowledge.markdown_indexer`."""
# বাংলা মন্তব্য (#2297 R3-1a): পুরোনো import path ভাঙা ঠেকাতে thin alias — canonical কোড core/knowledge/-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.knowledge.markdown_indexer")
