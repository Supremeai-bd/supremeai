"""Compatibility alias for :mod:`core.security.upload_validator`."""
# বাংলা মন্তব্য (#2297 R3): canonical security কোড এখন `core.security.upload_validator`-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.security.upload_validator")
