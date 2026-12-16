"""Compatibility alias for :mod:`core.security.ast_security_scanner`."""
# বাংলা মন্তব্য (#2297 R3): canonical security কোড এখন `core.security.ast_security_scanner`-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.security.ast_security_scanner")
