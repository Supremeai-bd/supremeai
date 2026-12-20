import sys as _sys

from .cognitive_pipeline_dispatcher import (
    CognitivePipelineDispatcher,
    MasterCognitiveOrchestrator,
    get_cognitive_pipeline_dispatcher,
    get_master_orchestrator,
)
from .periodic_task_scheduler import Orchestrator, PeriodicTaskScheduler
from .swarm_orchestrator import SwarmOrchestrator

# Dual-namespace self-alias: `core.orchestration` and `orchestration` must be one package object.
_sys.modules.setdefault("orchestration", _sys.modules[__name__])
_sys.modules.setdefault("core.orchestration", _sys.modules[__name__])


__all__ = [
    "CognitivePipelineDispatcher",
    "MasterCognitiveOrchestrator",
    "get_cognitive_pipeline_dispatcher",
    "get_master_orchestrator",
    "PeriodicTaskScheduler",
    "Orchestrator",
    "SwarmOrchestrator",
]
