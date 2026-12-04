"""Typed errors for the Control-Plane config write path (Phase 0).

বাংলা: dependency-মুক্ত module — supabase_client (low-level) আর config_service /
routes (high-level) দুই দিক থেকেই import করা যায়, circular import ছাড়া।
সবসময় ``core.services.config_errors`` path দিয়ে import করুন, যাতে exception
class-এর identity এক থাকে।
"""

from __future__ import annotations


class ConfigWriteError(RuntimeError):
    """Base class: a config/flag write did not persist."""


class ConfigBackendUnavailable(ConfigWriteError):
    """No DB client, or the write RPC is not installed (migration not applied).

    বাংলা: আগে PUT /config/{key} কোনো backend ছাড়াই নীরবে ``success`` দিত —
    এখন এই error দিয়ে সৎ 503 হয়।
    """


class ConfigVersionConflict(ConfigWriteError):
    """Optimistic-concurrency check failed (``expected_version`` mismatch)."""


class UnknownConfigKey(KeyError):
    """Key is not declared in ``core/services/config_registry.py`` (fail closed)."""


__all__ = [
    "ConfigBackendUnavailable",
    "ConfigVersionConflict",
    "ConfigWriteError",
    "UnknownConfigKey",
]
