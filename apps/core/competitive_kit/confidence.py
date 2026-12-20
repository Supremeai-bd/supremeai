"""বাংলা: competitive kit-এর confidence অংশ; পুরনো আচরণ অপরিবর্তিত।"""

from dataclasses import dataclass
from datetime import datetime


@dataclass
class ConfidenceScore:
    overall: float  # 0-1 overall confidence
    factual_accuracy: float  # How confident facts are correct
    source_support: float  # How well supported by sources
    certainty_language: float  # Does AI sound certain?
    internal_consistency: float  # Does response contradict itself?
    recency_check: float  # Is information recent?
    breakdown: dict[str, float]  # Detailed breakdown
    suggestions: list[str]  # How user can verify


class ConfidenceScorer:
    """
    Confidence Scoring System - BUILDS TRUST!

    Competitor Problem: AI sounds confident even when wrong (hallucinating)
    Our Solution: Show EXACTLY how confident we are, and why
    """

    def __init__(self):
        self.certainty_phrases_high = [
            "definitely",
            "certainly",
            "absolutely",
            "undoubtedly",
            "clearly",
            "obviously",
            "without doubt",
            "unquestionably",
        ]
        self.certainty_phrases_low = [
            "might",
            "may",
            "possibly",
            "perhaps",
            "could be",
            "seems like",
            "appears to",
            "I think",
            "probably",
        ]
        self.hedging_phrases = [
            "as far as i know",
            "to the best of my knowledge",
            "i believe",
            "if i recall correctly",
            "i'm not entirely sure",
            "it depends",
        ]

    def score_response(
        self, query: str, response: str, sources: list[dict] | None = None
    ) -> ConfidenceScore:
        sources = sources or []
        """
        Score confidence level of an AI response.
        Transparent about uncertainty!
        """
        # 1. Factual accuracy estimation
        factual = self._estimate_factual_accuracy(response, sources)

        # 2. Source support check
        source_support = self._check_source_support(response, sources)

        # 3. Certainty language analysis
        certainty_lang = self._analyze_certainty_language(response)

        # 4. Internal consistency check
        consistency = self._check_internal_consistency(response)

        # 5. Recency estimation
        recency = self._estimate_recency(query, response)

        # Calculate overall (weighted average)
        weights = {
            "factual_accuracy": 0.30,
            "source_support": 0.25,
            "certainty_language": 0.20,
            "internal_consistency": 0.15,
            "recency_check": 0.10,
        }

        overall = (
            factual * weights["factual_accuracy"]
            + source_support * weights["source_support"]
            + certainty_lang * weights["certainty_language"]
            + consistency * weights["internal_consistency"]
            + recency * weights["recency_check"]
        )

        # Generate suggestions
        suggestions = self._generate_suggestions(
            overall, factual, source_support, certainty_lang, consistency, recency
        )

        return ConfidenceScore(
            overall=round(overall, 2),
            factual_accuracy=round(factual, 2),
            source_support=round(source_support, 2),
            certainty_language=round(certainty_lang, 2),
            internal_consistency=round(consistency, 2),
            recency_check=round(recency, 2),
            breakdown={
                "Factual Accuracy": round(factual, 2),
                "Source Support": round(source_support, 2),
                "Certainty Match": round(certainty_lang, 2),
                "Internal Consistency": round(consistency, 2),
                "Information Recency": round(recency, 2),
            },
            suggestions=suggestions,
        )

    def _estimate_factual_accuracy(self, response: str, sources: list[dict]) -> float:
        """Estimate how likely factual claims are correct"""
        if not sources:
            # No sources = lower confidence
            base_confidence = 0.6

            # Look for specific numbers/dates (more likely verifiable)
            import re

            specific_claims = len(re.findall(r"\d{4}|\d+\.\d+|\$[\d,]+", response))
            specificity = min(specific_claims / 10, 1.0)

            return base_confidence - (specificity * 0.1)  # Specific without source = suspicious

        # With sources, higher confidence
        return 0.85

    def _check_source_support(self, response: str, sources: list[dict]) -> float:
        """Check how well response is supported by sources"""
        if not sources:
            return 0.3

        # More sources = higher support
        source_count = len(sources)
        base_score = min(source_count / 5, 1.0) * 0.8 + 0.2

        # Check for citation markers in response
        has_citations = bool(__import__("re").search(r"\[\d+\]", response))
        if has_citations:
            base_score += 0.1

        return min(base_score, 1.0)

    def _analyze_certainty_language(self, response: str) -> float:
        """Check if certainty level matches evidence"""
        response_lower = response.lower()

        high_certainty = sum(
            1 for phrase in self.certainty_phrases_high if phrase in response_lower
        )
        low_certainty = sum(1 for phrase in self.certainty_phrases_low if phrase in response_lower)
        hedging = sum(1 for phrase in self.hedging_phrases if phrase in response_lower)

        # Calculate net certainty from language
        total_certainty_signals = high_certainty + low_certainty + hedging
        if total_certainty_signals == 0:
            return 0.7  # Neutral

        language_certainty = (
            high_certainty * 1.0 + low_certainty * 0.4 + hedging * 0.3
        ) / total_certainty_signals

        return language_certainty

    def _check_internal_consistency(self, response: str) -> float:
        """Check if response contradicts itself"""
        sentences = response.split(". ")
        contradictions = 0

        # Simple contradiction detection
        for i, sent1 in enumerate(sentences):
            for sent2 in sentences[i + 1 :]:
                if self._are_contradictory(sent1, sent2):
                    contradictions += 1

        possible_contradictions = len(sentences) * (len(sentences) - 1) / 2
        consistency = 1 - (contradictions / max(possible_contradictions, 1))

        return max(min(consistency, 1.0), 0.0)

    def _are_contradictory(self, sent1: str, sent2: str) -> bool:
        """Check if two sentences contradict"""
        contradiction_pairs = [
            ("always", "never"),
            ("all", "no"),
            ("everyone", "no one"),
            ("is", "isn't"),
            ("does", "doesn't"),
            ("can", "cannot"),
        ]

        s1, s2 = sent1.lower(), sent2.lower()

        for pos, neg in contradiction_pairs:
            if (pos in s1 and neg in s2) or (neg in s1 and pos in s2):
                return True

        return False

    def _estimate_recency(self, query: str, response: str) -> float:
        """Estimate if information is recent"""
        import re

        # Look for date indicators
        current_year = datetime.now().year
        year_mentions = re.findall(r"\b(20\d{2})\b", response)

        if not year_mentions:
            return 0.5  # Unknown

        latest_year = max(int(y) for y in year_mentions)
        years_old = current_year - latest_year

        if years_old <= 1:
            return 1.0
        elif years_old <= 3:
            return 0.7
        elif years_old <= 5:
            return 0.4
        else:
            return 0.2

    def _generate_suggestions(
        self, overall, factual, source, certainty, consistency, recency
    ) -> list[str]:
        """Generate verification suggestions based on scores"""
        suggestions = []

        if overall < 0.5:
            suggestions.append("⚠️ This information may be unreliable. Verify independently.")

        if factual < 0.6:
            suggestions.append("🔍 Fact-check key claims using reliable sources.")

        if source < 0.5:
            suggestions.append("📚 Seek out authoritative sources on this topic.")

        if certainty > 0.8 and factual < 0.7:
            suggestions.append("⚠️ Response sounds more confident than evidence supports.")

        if consistency < 0.7:
            suggestions.append("🔄 Some parts of this response may contradict each other.")

        if recency < 0.5:
            suggestions.append("📅 Information may be outdated. Check for newer data.")

        if overall >= 0.8:
            suggestions.append("✅ High confidence response. Suitable for most purposes.")

        return suggestions if suggestions else ["✅ Response appears reliable."]
