"""Legacy import alias for :mod:`core.database.db_schema_gate`."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module('core.database.db_schema_gate')
