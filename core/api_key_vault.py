"""Compatibility alias for :mod:`core.security.api_key_vault`."""
# বাংলা মন্তব্য (#2297 R3): canonical security কোড এখন `core.security.api_key_vault`-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.security.api_key_vault")
