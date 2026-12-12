"""Facade — canonical implementation moved to core.agents.framework.autonomous_task_orchestrator (2026-08-25).

B2 (#2074): the intermediate bridge `core.agents.framework.langgraph_agent` was a
single-symbol re-export of the orchestrator; this last public hop now points at the
real implementation so the chain has exactly one indirection, not two.
"""

from core.agents.framework.autonomous_task_orchestrator import SupremeOrchestrator  # noqa: F401
