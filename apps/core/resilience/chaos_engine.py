import asyncio
import os
import random

from core.monitoring.logging_config import logger

# বাংলা মন্তব্য (#1654): no-arg probe-এর পুরনো pool অক্ষত; নতুন drill explicit-only।
_RANDOM_FAULT_TYPES = ("latency", "timeout", "cache_evict", "llm_down")
CHAOS_FAULT_TYPES = (*_RANDOM_FAULT_TYPES, "rate_limit_429", "memory_pressure")


class ChaosEngine:
    def __init__(self):
        # বাংলা মন্তব্য: opt-in ছাড়া কোনো fault নয়; production guard নিচে প্রতি কলে।
        self.enabled = os.getenv("ENABLE_CHAOS_MODE", "False").lower() == "true"

    async def inject_fault(self, fault_type: str | None = None) -> None:
        """বাংলা মন্তব্য: enabled drill-এ নির্দিষ্ট fault, নইলে পুরনো ৫% random probe।"""
        if not self.enabled or os.getenv("ENV", "local").strip().lower() in {"production", "prod"}:
            return

        if fault_type is None:
            if random.random() > 0.05:
                return
            fault_type = random.choice(_RANDOM_FAULT_TYPES)
        elif fault_type not in CHAOS_FAULT_TYPES:
            raise ValueError(f"Unknown chaos fault type: {fault_type}")

        # বাংলা মন্তব্য: শুধু synthetic delay/exception; Redis flush বা RAM allocation নয়।
        if fault_type == "latency":
            logger.warning("💉 Chaos: Injecting 2s latency to simulate network spike")
            await asyncio.sleep(2)
        elif fault_type == "timeout":
            logger.critical("💉 Chaos: Injecting artificial TimeoutError")
            raise TimeoutError("Simulated Chaos Timeout")
        elif fault_type == "cache_evict":
            logger.warning("💉 Chaos: Simulating Redis connection loss")
            raise ConnectionError("Simulated Redis Connection Loss")
        elif fault_type == "llm_down":
            logger.critical("💉 Chaos: Simulating LLM Provider failure")
            raise ConnectionError("Simulated LLM Provider Down")
        elif fault_type == "rate_limit_429":
            raise ConnectionError("Simulated provider rate limit: 429")
        elif fault_type == "memory_pressure":
            raise MemoryError("Simulated memory pressure")


chaos_engine = ChaosEngine()
