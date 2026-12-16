"""Compatibility alias for :mod:`core.mcp_runtime.mcp_policy_schema_generated`."""
# বাংলা মন্তব্য (#2297 R3): canonical MCP কোড এখন `core.mcp_runtime.mcp_policy_schema_generated`-এ।
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.mcp_runtime.mcp_policy_schema_generated")
