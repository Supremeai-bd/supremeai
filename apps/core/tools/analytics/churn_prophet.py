"""ChurnProphet compatibility wrapper pointing to agents/user_retention_risk_agent.py (C.2)."""

# বাংলা মন্তব্য: চুরন-প্রফেট — কোড ডুপ্লিকেশন এড়াতে agents/user_retention_risk_agent.py (canonical, C.2) থেকে ইম্পোর্ট করা হলো।

from __future__ import annotations

from agents.user_retention_risk_agent import (
    BehavioralScorer,
    ChurnProphet,
    ChurnRiskScore,
    RetentionStrategist,
    RetentionStrategy,
    RiskLevel,
    UserSegment,
)

__all__ = [
    "BehavioralScorer",
    "ChurnProphet",
    "ChurnRiskScore",
    "RetentionStrategist",
    "RetentionStrategy",
    "RiskLevel",
    "UserSegment",
]
