"""SupremeAI browser domain package.

Holds the autonomous/swarm browser runtimes (``ghost_tower``, ``runtime`` et al.).
Made a regular package (post-monorepo-migration) so domain-boundary tooling
such as ``import-linter`` (.importlinter) can resolve ``apps.browser`` as a
top-level contract module, consistent with ``apps.core`` and ``apps.gateway``.
"""
