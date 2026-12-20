"""বাংলা: competitive kit-এর স্থিতিশীল import facade; বাস্তব implementation বিষয়ভিত্তিক।

পুরনো public নামগুলো একই path-এ re-export হয়। Clock monkeypatch-এর মতো
implementation-level seam এখন সংশ্লিষ্ট submodule-এ (যেমন citations.datetime)।
CLI: python -m core.competitive_kit --help
"""

import asyncio as asyncio
import hashlib as hashlib
import math as math
import time as time
from dataclasses import dataclass as dataclass
from datetime import datetime as datetime
from datetime import timedelta as timedelta
from enum import Enum as Enum
from typing import Any as Any

from core.llm.llm_gateway.errors import GatewayUnavailableError as GatewayUnavailableError
from core.monitoring.logging_config import logger as logger

from .citations import CitationVerifier as CitationVerifier
from .citations import VerifiedCitation as VerifiedCitation
from .confidence import ConfidenceScore as ConfidenceScore
from .confidence import ConfidenceScorer as ConfidenceScorer
from .context import MemoryFragment as MemoryFragment
from .context import SmartContextManager as SmartContextManager
from .demo import demonstrate_competitive_advantages as demonstrate_competitive_advantages
from .personality import PERSONALITIES as PERSONALITIES
from .personality import PersonalityConfig as PersonalityConfig
from .personality import PersonalityEngine as PersonalityEngine
from .personality import PersonalityType as PersonalityType
from .routing import LLMProvider as LLMProvider
from .routing import MultiLLMRouter as MultiLLMRouter
from .safety import SAFETY_CONFIGS as SAFETY_CONFIGS
from .safety import SafetyLevel as SafetyLevel
from .safety import SafetyRule as SafetyRule
from .safety import TunableSafetyLayer as TunableSafetyLayer

# বাংলা: আগে import-যোগ্য optional capability-ও অক্ষত; কোনো network call নয়।
try:
    import httpx as requests

    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False
