"""Legacy import alias for :mod:`core.database.ssl_context`."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module('core.database.ssl_context')
