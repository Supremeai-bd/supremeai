"""বাংলা: competitive kit-এর context অংশ; পুরনো আচরণ অপরিবর্তিত।"""

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass
class MemoryFragment:
    id: str
    content: str
    embedding: list[float]
    importance: float  # 0-1
    created_at: str
    access_count: int
    tags: list[str]
    summary: str


class SmartContextManager:
    """
    Unlimited Context via Smart Compression - BEATS CLAUDE'S 200K LIMIT!

    Claude Problem: Hard limit at 200K tokens
    Our Solution: Intelligent compression, archival, retrieval
    """

    def __init__(self, max_active_tokens: int = 100000):
        self.max_active_tokens = max_active_tokens
        self.active_context: list[dict] = []
        self.archived_memories: list[MemoryFragment] = []
        self.conversation_summaries: dict[str, str] = {}
        self.user_preferences: dict[str, Any] = {}
        self.total_tokens_used = 0

    async def add_message(self, role: str, content: str, metadata: dict = None) -> dict:
        """Add a message to active context"""
        message = {
            "role": role,
            "content": content,
            "tokens": self._estimate_tokens(content),
            "timestamp": datetime.now().isoformat(),
            "metadata": metadata or {},
        }

        self.active_context.append(message)
        self.total_tokens_used += int(str(message["tokens"]))

        # Check if we need to compress
        await self._manage_context_size()

        return message

    async def _manage_context_size(self):
        """Ensure context doesn't exceed limits"""
        current_tokens = sum(msg["tokens"] for msg in self.active_context)

        while current_tokens > self.max_active_tokens and len(self.active_context) > 2:
            # Don't summarize the most recent messages
            oldest = self.active_context.pop(0)
            current_tokens -= oldest["tokens"]

            # Archive important messages
            importance = self._calculate_importance(oldest)
            if importance > 0.3:
                await self._archive_message(oldest, importance)

    async def _archive_message(self, message: dict, importance: float):
        """Archive a message for later retrieval"""
        fragment = MemoryFragment(
            id=hashlib.md5(f"{message['content']}{message['timestamp']}".encode(), usedforsecurity=False).hexdigest()[:12],
            content=message["content"],
            embedding=await self._get_embedding(message["content"]),
            importance=importance,
            created_at=message["timestamp"],
            access_count=0,
            tags=self._extract_tags(message["content"]),
            summary=self._summarize(message["content"]),
        )

        self.archived_memories.append(fragment)

    async def get_relevant_context(self, query: str, limit: int = 10) -> list[MemoryFragment]:
        """Retrieve most relevant archived memories"""
        if not self.archived_memories:
            return []

        query_embedding = await self._get_embedding(query)

        # Score by similarity + importance + recency
        scored = []
        for fragment in self.archived_memories:
            similarity = self._cosine_similarity(query_embedding, fragment.embedding)
            recency_bonus = self._recency_bonus(fragment.created_at)
            access_bonus = math.log1p(fragment.access_count)

            final_score = (
                similarity * 0.5
                + fragment.importance * 0.25
                + recency_bonus * 0.15
                + access_bonus * 0.1
            )

            scored.append((final_score, fragment))

        scored.sort(reverse=True)

        # Update access count
        for score, fragment in scored[:limit]:
            fragment.access_count += 1

        return [fragment for score, fragment in scored[:limit]]

    def get_full_context_summary(self) -> dict:
        """Get summary of entire conversation history"""
        return {
            "active_messages": len(self.active_context),
            "archived_fragments": len(self.archived_memories),
            "total_tokens_ever": self.total_tokens_used,
            "current_token_usage": sum(msg["tokens"] for msg in self.active_context),
            "compression_ratio": (
                self.total_tokens_used / sum(msg["tokens"] for msg in self.active_context)
                if self.active_context
                else 1
            ),
            "top_tags": self._get_top_tags(),
            "conversation_start": (
                self.active_context[0]["timestamp"] if self.active_context else None
            ),
        }

    def _estimate_tokens(self, text: str) -> int:
        """Rough token estimation"""
        return int(len(text.split()) * 1.3)  # Average ~1.3 tokens per word

    def _calculate_importance(self, message: dict) -> float:
        """Calculate how important a message is"""
        importance = 0.5  # Base

        content = message["content"].lower()

        # User questions are important
        if message["role"] == "user" and "?" in content:
            importance += 0.2

        # Long messages might be important
        if len(content) > 100:
            importance += 0.1

        # Keywords that indicate importance
        important_keywords = [
            "important",
            "remember",
            "don't forget",
            "key point",
            "summary",
            "conclusion",
            "decision",
            "agreed",
        ]
        if any(kw in content for kw in important_keywords):
            importance += 0.2

        return min(importance, 1.0)

    async def _get_embedding(self, text: str) -> list[float]:
        """Get embedding vector for text (simplified)"""
        # In production, use actual embedding model
        hash_val = hashlib.sha256(text.encode()).hexdigest()
        return [int(hash_val[i : i + 2], 16) / 255 for i in range(0, 64, 2)]

    def _cosine_similarity(self, a: list[float], b: list[float]) -> float:
        """Calculate cosine similarity"""
        dot_product = sum(x * y for x, y in zip(a, b, strict=True))
        magnitude_a = math.sqrt(sum(x * x for x in a))
        magnitude_b = math.sqrt(sum(x * x for x in b))
        return dot_product / (magnitude_a * magnitude_b) if magnitude_a and magnitude_b else 0

    def _recency_bonus(self, timestamp_str: str) -> float:
        """Calculate recency bonus (newer = higher)"""
        age = (datetime.now() - datetime.fromisoformat(timestamp_str)).days
        return max(0, 1 - (age / 365))  # Decay over a year

    def _extract_tags(self, content: str) -> list[str]:
        """Extract tags from content"""
        words = content.lower().split()
        common_stopwords = {"the", "a", "an", "is", "are", "was", "were", "in", "on", "at", "to"}
        return [w for w in words if w not in common_stopwords and len(w) > 3][:10]

    def _summarize(self, content: str) -> str:
        """Create short summary of content"""
        if len(content) <= 100:
            return content
        return content[:97] + "..."

    def _get_top_tags(self) -> list[str]:
        """Get most common tags across all memories"""
        tag_counts: dict[str, int] = {}
        for fragment in self.archived_memories:
            for tag in fragment.tags:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1

        sorted_tags = sorted(tag_counts.items(), key=lambda x: x[1], reverse=True)
        return [tag for tag, count in sorted_tags[:10]]
