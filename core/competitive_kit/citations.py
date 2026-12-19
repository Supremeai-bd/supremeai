"""বাংলা: competitive kit-এর citations অংশ; পুরনো আচরণ অপরিবর্তিত।"""

import asyncio
from dataclasses import dataclass
from datetime import datetime


@dataclass
class VerifiedCitation:
    id: int
    url: str
    title: str
    snippet: str
    is_valid: bool
    status_code: int
    relevance_score: float
    domain_authority: float
    last_verified: str


class CitationVerifier:
    """
    Citation Verification System - IMPROVES ON PERPLEXITY!

    Perplexity Problem: Sometimes generates fake/non-existent citations
    Our Solution: Validate EVERY link before showing to user
    """

    def __init__(self):
        self.verification_cache: dict[str, VerifiedCitation] = {}
        self.domain_authority_cache: dict[str, float] = {
            "wikipedia.org": 0.92,
            "github.com": 0.88,
            "stackoverflow.com": 0.87,
            "medium.com": 0.75,
            "reddit.com": 0.70,
            "news.ycombinator.com": 0.82,
            "arxiv.org": 0.95,
            "scholar.google.com": 0.98,
            "nature.com": 0.97,
            "science.org": 0.96,
        }

    async def verify_citation(
        self, url: str, title: str = "", snippet: str = ""
    ) -> VerifiedCitation:
        """
        Verify a citation URL exists and is relevant.
        Returns verified citation object.
        """
        # Check cache first
        if url in self.verification_cache:
            cached = self.verification_cache[url]
            # Reverify if older than 24 hours
            # বাংলা (রিভিউ-ফিক্স): timedelta-এর `.hours` অ্যাট্রিবিউট নেই — প্রতি
            # cache-hit এ AttributeError হত, ক্যাশ আসলে কখনোই কাজ করেনি।
            age_seconds = (datetime.now() - datetime.fromisoformat(cached.last_verified)).total_seconds()
            if age_seconds < 24 * 3600:
                return cached

        # Perform verification
        try:
            import aiohttp

            async with aiohttp.ClientSession() as session:
                async with session.head(url, timeout=10, allow_redirects=True) as response:
                    status_code = response.status
                    is_valid = 200 <= status_code < 400

            # Get domain authority
            from urllib.parse import urlparse

            domain = urlparse(url).netloc
            authority = self.domain_authority_cache.get(domain, 0.5)

            # Calculate relevance (simple heuristic)
            relevance = self._calculate_relevance(title, snippet, url)

            citation = VerifiedCitation(
                id=len(self.verification_cache) + 1,
                url=url,
                title=title,
                snippet=snippet,
                is_valid=is_valid,
                status_code=status_code,
                relevance_score=relevance,
                domain_authority=authority,
                last_verified=datetime.now().isoformat(),
            )

            self.verification_cache[url] = citation
            return citation

        except Exception as e:
            from core.monitoring.logging_config import logger

            logger.warning(f"Error: {e}")
            return VerifiedCitation(
                id=-1,
                url=url,
                title=title,
                snippet=snippet,
                is_valid=False,
                status_code=0,
                relevance_score=0,
                domain_authority=0,
                last_verified=datetime.now().isoformat(),
            )

    async def verify_all_citations(self, citations: list[dict]) -> list[VerifiedCitation]:
        """Verify multiple citations in parallel"""
        tasks = [
            self.verify_citation(cit.get("url", ""), cit.get("title", ""), cit.get("snippet", ""))
            for cit in citations
        ]

        return await asyncio.gather(*tasks)

    def _calculate_relevance(self, title: str, snippet: str, url: str) -> float:
        """Calculate how relevant a source is"""
        # Simple relevance scoring
        score = 0.5  # Base score

        if title and snippet:
            # Title-snippet overlap
            title_words = set(title.lower().split())
            snippet_words = set(snippet.lower().split())
            overlap = len(title_words & snippet_words)
            score += min(overlap / 10, 0.3)

        # Domain bonus
        from urllib.parse import urlparse

        domain = urlparse(url).netloc
        if domain in self.domain_authority_cache:
            score += self.domain_authority_cache[domain] * 0.2

        return min(score, 1.0)

    def get_verification_stats(self) -> dict:
        """Get statistics on verified citations"""
        total = len(self.verification_cache)
        valid = sum(1 for c in self.verification_cache.values() if c.is_valid)

        return {
            "total_verified": total,
            "valid_count": valid,
            "invalid_count": total - valid,
            "validation_rate": round(valid / total, 2) if total > 0 else 0,
            "average_domain_authority": round(
                sum(c.domain_authority for c in self.verification_cache.values()) / total, 2
            )
            if total > 0
            else 0,
        }
