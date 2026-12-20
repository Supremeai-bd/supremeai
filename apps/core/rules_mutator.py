"""Backward compatibility shim for core.rules_mutator.

Canonical domain module: core.security.ip_blocklist_manager
"""

from core.security.ip_blocklist_manager import IPBlocklistManager, RulesMutator

__all__ = ["RulesMutator", "IPBlocklistManager"]
