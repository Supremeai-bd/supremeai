"""বাংলা: competitive kit-এর routing অংশ; পুরনো আচরণ অপরিবর্তিত।"""

import hashlib
import time
from dataclasses import dataclass

from core.llm.llm_gateway.errors import GatewayUnavailableError


@dataclass
class LLMProvider:
    name: str
    models: list[str]
    free_tier_limit: int
    cost_per_1k_tokens: float
    strengths: list[str]
    weaknesses: list[str]
    avg_latency_ms: int
    max_context_tokens: int


class MultiLLMRouter:
    """
    Multi-LLM Router - USE COMPETITORS AS OUR MUSCLE!

    Strategy: Route to best provider for each task
    - Free providers first (Gemini, Groq)
    - Cheapest for simple tasks (GPT-4o Mini)
    - Best quality for complex tasks (Claude Opus)
    """

    PROVIDERS = {
        "gemini": LLMProvider(
            name="Google Gemini",
            models=["gemini-2.5-flash", "gemini-2.5-pro"],
            free_tier_limit=1500,
            cost_per_1k_tokens=0.0,  # FREE!
            strengths=["Fast", "Free tier", "Multimodal", "Long context"],
            weaknesses=["Inconsistent quality", "Privacy concerns"],
            avg_latency_ms=800,
            max_context_tokens=1000000,
        ),
        "groq": LLMProvider(
            name="Groq",
            models=["llama-3.1-70b", "mixtral-8x7b"],
            free_tier_limit=14400,
            cost_per_1k_tokens=0.0,  # FREE!
            strengths=["Very fast", "Generous free tier", "Open source models"],
            weaknesses=["Less capable than GPT-4/Claude", "Limited models"],
            avg_latency_ms=300,
            max_context_tokens=32000,
        ),
        "openai": LLMProvider(
            name="OpenAI",
            models=["gpt-4o-mini", "gpt-4o", "o1-preview"],
            free_tier_limit=0,
            cost_per_1k_tokens=0.15,  # For gpt-4o-mini
            strengths=["High quality", "Ecosystem", "Reliable"],
            weaknesses=["Expensive", "Over-censored", "Generic responses"],
            avg_latency_ms=1200,
            max_context_tokens=128000,
        ),
        "anthropic": LLMProvider(
            name="Anthropic Claude",
            models=["claude-3-haiku", "claude-3-sonnet", "claude-opus-4"],
            free_tier_limit=0,
            cost_per_1k_tokens=0.25,  # For haiku
            strengths=["Highest quality", "Honest", "Safe by design"],
            weaknesses=["Slow", "Expensive API", "200K context limit"],
            avg_latency_ms=2500,
            max_context_tokens=200000,
        ),
    }

    def __init__(self):
        self.usage_tracker: dict[str, dict] = {
            provider: {"count": 0, "tokens": 0, "cost": 0.0} for provider in self.PROVIDERS
        }
        self.cache: dict[str, tuple[str, str]] = {}  # prompt_hash -> (response, provider)

    async def route_request(
        self, prompt: str, task_type: str = "auto", prefer_free: bool = True, max_cost: float = 0.01
    ) -> dict:
        """
        Route request to optimal LLM provider.
        Returns: {response, provider, model, cost, latency}
        """
        # Check cache first
        prompt_hash = hashlib.md5(prompt.encode(), usedforsecurity=False).hexdigest()[:16]
        if prompt_hash in self.cache:
            cached_response, cached_provider = self.cache[prompt_hash]
            return {
                "response": cached_response,
                "provider": cached_provider,
                "model": "cached",
                "cost": 0.0,
                "latency_ms": 50,
                "cached": True,
            }

        # Determine task type if auto
        if task_type == "auto":
            task_type = self._detect_task_type(prompt)

        # Select provider
        provider_name = self._select_provider(task_type, prefer_free, max_cost)
        provider = self.PROVIDERS[provider_name]

        # Select best model for this provider
        model = self._select_model(provider, task_type)

        # Simulate API call (replace with actual calls)
        start_time = time.time()
        response = await self._call_llm(provider_name, model, prompt)
        latency = int((time.time() - start_time) * 1000)

        # Calculate cost
        cost = self._calculate_cost(provider_name, prompt, response)

        # Track usage
        self.usage_tracker[provider_name]["count"] += 1
        self.usage_tracker[provider_name]["tokens"] += len(prompt.split()) + len(response.split())
        self.usage_tracker[provider_name]["cost"] += cost

        # Cache result
        self.cache[prompt_hash] = (response, provider_name)

        # Clean old cache entries
        if len(self.cache) > 1000:
            keys_to_delete = list(self.cache.keys())[:200]
            for k in keys_to_delete:
                del self.cache[k]

        return {
            "response": response,
            "provider": provider_name,
            "model": model,
            "cost": cost,
            "latency_ms": latency,
            "cached": False,
        }

    def _detect_task_type(self, prompt: str) -> str:
        """Detect type of task from prompt"""
        prompt_lower = prompt.lower()

        if any(
            kw in prompt_lower for kw in ["write code", "program", "function", "debug", "fix bug"]
        ):
            return "coding"
        elif any(kw in prompt_lower for kw in ["write", "essay", "story", "poem", "creative"]):
            return "creative_writing"
        elif any(kw in prompt_lower for kw in ["explain", "what is", "how does", "why"]):
            return "qa"
        elif any(kw in prompt_lower for kw in ["summarize", "analyze", "compare"]):
            return "analysis"
        elif any(kw in prompt_lower for kw in ["translate", "language"]):
            return "translation"
        else:
            return "general"

    def _select_provider(self, task_type: str, prefer_free: bool, max_cost: float) -> str:
        """Select best provider for task"""
        if prefer_free:
            # Try free providers first
            for provider_name in ["gemini", "groq"]:
                provider = self.PROVIDERS[provider_name]
                usage = self.usage_tracker[provider_name]

                if usage["count"] < provider.free_tier_limit:
                    return provider_name

        # Fall back to cheapest paid option
        if task_type == "coding":
            return "openai"  # GPT-4 good for coding
        elif task_type in ["creative_writing", "analysis"]:
            return "anthropic"  # Claude best for writing/analysis
        else:
            return "openai"  # Default to OpenAI

    def _select_model(self, provider: LLMProvider, task_type: str) -> str:
        """Select best model from provider for task"""
        if provider.name == "Google Gemini":
            if task_type in ["analysis", "coding"]:
                return "gemini-2.5-pro"  # Better quality
            return "gemini-2.5-flash"  # Faster & free

        elif provider.name == "OpenAI":
            if task_type == "coding":
                return "o1-preview"  # Best reasoning
            return "gpt-4o-mini"  # Cheapest good quality

        elif provider.name == "Anthropic Claude":
            if task_type in ["creative_writing", "analysis"]:
                return "claude-opus-4"  # Best quality
            return "claude-3-haiku"  # Cheapest

        else:  # Groq
            return "llama-3.1-70b"  # Best available

    async def _call_llm(self, provider: str, model: str, prompt: str) -> str:
        """Call the REAL LLM gateway (M03 P1: fabricated response removed).

        বাংলা মন্তব্য: আগে এখানে বানানো উত্তর ছিল —
        ``f"[Response from {provider}/{model}] …"`` — একটি স্লিপ-কল দিয়ে। এটি
        False-Assurance ছিল: কলার ভুয়া সাফল্য পেত। এখন প্রকৃত গেটওয়ে
        ``llm_gateway.acompletion``-এ ডেলিগেট করা হয়; গেটওয়ে ব্যর্থ হলে
        স্ট্রাকচার্ড :class:`GatewayUnavailableError` — কখনো বানানো টেক্সট নয়।
        """
        try:
            from core.llm.llm_gateway import llm_gateway

            resp = await llm_gateway.acompletion(
                prompt=prompt,
                task_type="competitive_route",
                stream=False,
            )
            text = resp.get("text") if isinstance(resp, dict) else str(resp)
            if not text:
                # বাংলা: খালি উত্তরও একটি সৎ ব্যর্থতা — ফেক প্লেসহোল্ডার নয়।
                raise GatewayUnavailableError(f"Gateway returned empty text for {provider}/{model}")
            return text
        except GatewayUnavailableError:
            raise
        except Exception as exc:
            # বাংলা: গেটওয়ে/provider অপ্রাপ্যতা স্ট্রাকচার্ড এররে স্বচ্ছ হয় —
            # নীরব পাস বা বানানো fallback নয়।
            raise GatewayUnavailableError(
                f"LLM gateway unavailable for {provider}/{model}: {exc}"
            ) from exc

    def _calculate_cost(self, provider: str, prompt: str, response: str) -> float:
        """Calculate cost for this request"""
        prov = self.PROVIDERS[provider]
        input_tokens = len(prompt.split())
        output_tokens = len(response.split())

        return ((input_tokens + output_tokens) / 1000) * prov.cost_per_1k_tokens

    def get_usage_stats(self) -> dict:
        """Get comprehensive usage statistics"""
        total_requests = sum(t["count"] for t in self.usage_tracker.values())
        total_cost = sum(t["cost"] for t in self.usage_tracker.values())
        total_tokens = sum(t["tokens"] for t in self.usage_tracker.values())

        savings_vs_openai_only = total_tokens / 1000 * 0.15 - total_cost  # If all went to OpenAI

        return {
            "total_requests": total_requests,
            "total_cost_usd": round(total_cost, 4),
            "total_tokens": total_tokens,
            "savings_vs_openai_only": round(savings_vs_openai_only, 2),
            "by_provider": {
                name: {
                    "requests": stats["count"],
                    "tokens": stats["tokens"],
                    "cost": round(stats["cost"], 4),
                    "percentage": round(stats["count"] / total_requests * 100, 1)
                    if total_requests > 0
                    else 0,
                }
                for name, stats in self.usage_tracker.items()
            },
            "cache_hit_rate": round(
                sum(1 for v in self.cache.values() if v) / max(len(self.cache), 1), 2
            )
            if self.cache
            else 0,
        }
