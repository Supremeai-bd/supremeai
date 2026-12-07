"""SupremeAI 2.0 Unified Agents Package SSOT."""

import sys as _sys

from .churn_prophet import ChurnProphet
from .headless_terminal_agent import HeadlessTerminalAgent
from .insight_mage import InsightMage
from .internet_monitor_agent import InternetMonitorAgent
from .morphic_adapter import MorphicAdapter
from .performance_guardian import PerformanceGuardian
from .sentinel_agent import SentinelAgent
from .skill_gc import SkillGarbageCollector
from .skill_ingestor import SkillIngestor
from .skill_librarian import SkillLibrarian
from .vulnerability_prophet import VulnerabilityProphet

# Dual-namespace self-alias: `core.agents` and `agents` must be one package object.
_sys.modules.setdefault("agents", _sys.modules[__name__])
_sys.modules.setdefault("core.agents", _sys.modules[__name__])


__all__ = [
    "ChurnProphet",
    "HeadlessTerminalAgent",
    "InsightMage",
    "InternetMonitorAgent",
    "MorphicAdapter",
    "PerformanceGuardian",
    "SentinelAgent",
    "SkillGarbageCollector",
    "SkillIngestor",
    "SkillLibrarian",
    "VulnerabilityProphet",
]
