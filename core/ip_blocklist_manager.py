"""Compatibility alias for :mod:`core.security.ip_blocklist_manager`."""
# বাংলা মন্তব্য (#2297 R3): canonical security কোড এখন `core.security.ip_blocklist_manager`-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.security.ip_blocklist_manager")
