"""
Backward compatibility bridge: re-export all from data_trend_anomaly_agent.
Preserves legacy imports for 'agents.insight_mage' and 'backend.agents.insight_mage'.
"""

try:
    from .data_trend_anomaly_agent import (  # noqa: F401
        ANOMALY_Z_THRESHOLD,
        DEFAULT_WINDOW_DAYS,
        MAX_CACHE_TTL_SECONDS,
        TREND_MIN_POINTS,
        AnomalyResult,
        DataTrendAnomalyAgent,
        DataTrendAnomalyDetector,
        InsightMage,
        ReportFormatter,
        ReportResult,
        TrendDetector,
        TrendResult,
        get_data_trend_anomaly_agent,
        get_insight_mage,
    )
except ImportError:
    from agents.data_trend_anomaly_agent import (  # noqa: F401
        ANOMALY_Z_THRESHOLD,
        DEFAULT_WINDOW_DAYS,
        MAX_CACHE_TTL_SECONDS,
        TREND_MIN_POINTS,
        AnomalyResult,
        DataTrendAnomalyAgent,
        DataTrendAnomalyDetector,
        InsightMage,
        ReportFormatter,
        ReportResult,
        TrendDetector,
        TrendResult,
        get_data_trend_anomaly_agent,
        get_insight_mage,
    )
import sys as _sys

# Dual-namespace self-alias: `core.<mod>` and `<mod>` must be one module object.
_sys.modules.setdefault("agents.insight_mage", _sys.modules[__name__])
_sys.modules.setdefault("core.agents.insight_mage", _sys.modules[__name__])
_parent_pkg = _sys.modules.get("agents") or _sys.modules.get("core.agents")
if _parent_pkg is not None:
    _sys.modules.setdefault("agents", _parent_pkg)
    _sys.modules.setdefault("core.agents", _parent_pkg)


__all__ = [
    "ANOMALY_Z_THRESHOLD",
    "DEFAULT_WINDOW_DAYS",
    "MAX_CACHE_TTL_SECONDS",
    "TREND_MIN_POINTS",
    "DataTrendAnomalyDetector",
    "AnomalyResult",
    "DataTrendAnomalyAgent",
    "InsightMage",
    "ReportFormatter",
    "ReportResult",
    "TrendDetector",
    "TrendResult",
    "get_data_trend_anomaly_agent",
    "get_insight_mage",
]
