"""
Backward compatibility bridge: re-export all from user_retention_risk_agent.
Preserves legacy imports and test patching targets for 'backend.agents.churn_prophet'.
"""

try:
    from .user_retention_risk_agent import (  # noqa: F401
        CHURN_WEIGHTS,
        RETENTION_TEMPLATES,
        BehavioralScorer,
        ChurnProphet,
        ChurnRiskScore,
        RetentionStrategist,
        RetentionStrategy,
        RiskLevel,
        UserRetentionRiskAgent,
        UserSegment,
        get_churn_prophet,
        get_user_retention_risk_agent,
    )
except ImportError:
    from agents.user_retention_risk_agent import (  # noqa: F401
        CHURN_WEIGHTS,
        RETENTION_TEMPLATES,
        BehavioralScorer,
        ChurnProphet,
        ChurnRiskScore,
        RetentionStrategist,
        RetentionStrategy,
        RiskLevel,
        UserRetentionRiskAgent,
        UserSegment,
        get_churn_prophet,
        get_user_retention_risk_agent,
    )
import sys as _sys

# Dual-namespace self-alias: `core.<mod>` and `<mod>` must be one module object.
_sys.modules.setdefault("agents.churn_prophet", _sys.modules[__name__])
_sys.modules.setdefault("core.agents.churn_prophet", _sys.modules[__name__])
_parent_pkg = _sys.modules.get("agents") or _sys.modules.get("core.agents")
if _parent_pkg is not None:
    _sys.modules.setdefault("agents", _parent_pkg)
    _sys.modules.setdefault("core.agents", _parent_pkg)


__all__ = [
    "CHURN_WEIGHTS",
    "RETENTION_TEMPLATES",
    "BehavioralScorer",
    "ChurnProphet",
    "ChurnRiskScore",
    "RetentionStrategist",
    "RetentionStrategy",
    "RiskLevel",
    "UserRetentionRiskAgent",
    "UserSegment",
    "get_churn_prophet",
    "get_user_retention_risk_agent",
]
