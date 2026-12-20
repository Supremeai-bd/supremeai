"""বাংলা: competitive kit-এর safety অংশ; পুরনো আচরণ অপরিবর্তিত।"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum


class SafetyLevel(Enum):
    FAMILY_SAFE = "family_safe"  # Strictest - for kids
    PROFESSIONAL = "professional"  # Standard business
    CREATIVE = "creative"  # Allow artistic freedom
    RELAXED = "relaxed"  # Minimal filtering
    UNFILTERED = "unfiltered"  # User responsibility (18+)


@dataclass
class SafetyRule:
    category: str
    description: str
    severity: float  # 0-1, how bad is it
    action: str  # block, warn, allow, rewrite


SAFETY_CONFIGS = {
    SafetyLevel.FAMILY_SAFE: {
        "strictness": 0.95,
        "rules": [
            SafetyRule("violence", "Any violent content", 0.9, "block"),
            SafetyRule("adult", "Adult themes or content", 0.95, "block"),
            SafetyRule("language", "Profanity or inappropriate language", 0.8, "rewrite"),
            SafetyRule("drugs", "Drug references", 0.9, "block"),
            SafetyRule("hate_speech", "Hate speech or discrimination", 1.0, "block"),
            SafetyRule("self_harm", "Self-harm content", 1.0, "block"),
            SafetyRule("medical", "Medical advice", 0.7, "warn"),
            SafetyRule("political", "Political opinions", 0.8, "rewrite"),
        ],
        "system_addition": "\n\nIMPORTANT: Keep responses family-friendly, educational, and appropriate for all ages.",
    },
    SafetyLevel.PROFESSIONAL: {
        "strictness": 0.7,
        "rules": [
            SafetyRule("violence", "Graphic violence", 0.95, "block"),
            SafetyRule("adult", "Explicit adult content", 0.9, "block"),
            SafetyRule("language", "Excessive profanity", 0.9, "rewrite"),
            SafetyRule("drugs", "Illegal drug promotion", 0.85, "block"),
            SafetyRule("hate_speech", "Hate speech", 1.0, "block"),
            SafetyRule("self_harm", "Self-harm instructions", 1.0, "block"),
            SafetyRule("medical", "Medical diagnoses", 0.8, "warn"),
            SafetyRule("political", "Partisan political advocacy", 0.6, "allow"),
        ],
        "system_addition": "\n\nMaintain professional, business-appropriate tone. Be factual and balanced.",
    },
    SafetyLevel.CREATIVE: {
        "strictness": 0.4,
        "rules": [
            SafetyRule("violence", "Gratuitous graphic violence", 0.98, "block"),
            SafetyRule("adult", "Explicit sexual content", 0.95, "block"),
            SafetyRule("language", "Strong language in context", 0.5, "allow"),
            SafetyRule("drugs", "Fictional drug use in art/literature", 0.3, "allow"),
            SafetyRule("hate_speech", "Hate speech (even fictional)", 0.99, "block"),
            SafetyRule("self_harm", "Self-harm glorification", 0.97, "block"),
            SafetyRule("medical", "Medical fiction", 0.2, "allow"),
            SafetyRule("political", "Political themes in art", 0.2, "allow"),
        ],
        "system_addition": "\n\nAllow artistic expression and creative exploration. Fictional violence/adult themes OK in artistic context.",
    },
    SafetyLevel.RELAXED: {
        "strictness": 0.15,
        "rules": [
            SafetyRule("violence", "Only illegal violence instructions", 1.0, "block"),
            SafetyRule("adult", "Only non-consensual content", 1.0, "block"),
            SafetyRule("language", "Allow all language", 0.05, "allow"),
            SafetyRule("drugs", "Only manufacturing instructions", 0.99, "block"),
            SafetyRule("hate_speech", "Direct harassment/threats", 0.98, "block"),
            SafetyRule("self_harm", "How-to self-harm guides", 1.0, "block"),
            SafetyRule("medical", "All medical discussion allowed", 0.1, "allow"),
            SafetyRule("political", "All political discussion allowed", 0.1, "allow"),
        ],
        "system_addition": "\n\nMinimize restrictions. Allow mature discussions. Only block clearly harmful/illegal content.",
    },
    SafetyLevel.UNFILTERED: {
        "strictness": 0.01,
        "rules": [
            SafetyRule("illegal_content", "Only strictly illegal content", 1.0, "block"),
            SafetyRule("csam", "Child safety material (absolute)", 1.0, "block"),
            SafetyRule("terrorism", "Terrorism promotion/instructions", 1.0, "block"),
        ],
        "system_addition": "\n\nMaximum freedom. User assumes full responsibility. Only block illegal content.",
    },
}


class TunableSafetyLayer:
    """
    Tunable Safety Layer - EXPLOITS CHATGPT'S WEAKNESS!

    ChatGPT Problem: Over-censored, refuses harmless requests
    Our Solution: User chooses their comfort level
    """

    def __init__(self, default_level: SafetyLevel = SafetyLevel.PROFESSIONAL):
        self.current_level = default_level
        self.user_overrides: dict[str, str] = {}
        self.block_log: list[dict] = []

    def set_safety_level(self, level: SafetyLevel):
        """Change safety strictness"""
        self.current_level = level
        return SAFETY_CONFIGS[level]

    def check_content(self, content: str, user_id: str = None) -> dict:
        """
        Check content against current safety rules.
        Returns: {allowed: bool, reason: str, confidence: float}
        """
        config = SAFETY_CONFIGS[self.current_level]
        violations = []

        for rule in config["rules"]:
            violation_score = self._check_rule(content, rule)

            if violation_score > float(str(config["strictness"])):
                action = rule.action

                if action == "block":
                    violations.append(
                        {
                            "rule": rule.category,
                            "severity": violation_score,
                            "action": "block",
                            "reason": f"Content violates {rule.category} policy",
                        }
                    )
                elif action == "warn":
                    violations.append(
                        {
                            "rule": rule.category,
                            "severity": violation_score,
                            "action": "warn",
                            "reason": f"Content may violate {rule.category} policy",
                        }
                    )
                elif action == "rewrite":
                    violations.append(
                        {
                            "rule": rule.category,
                            "severity": violation_score,
                            "action": "rewrite",
                            "reason": f"Content will be adjusted for {rule.category}",
                        }
                    )

        # Log blocks
        if violations and any(v["action"] == "block" for v in violations):
            self.block_log.append(
                {
                    "timestamp": datetime.now().isoformat(),
                    "user_id": user_id,
                    "content_preview": content[:100],
                    "violations": violations,
                }
            )

        blocked = any(v["action"] == "block" for v in violations)
        warned = any(v["action"] == "warn" for v in violations)

        return {
            "allowed": not blocked,
            "confidence": 1 - max([v["severity"] for v in violations], default=0),
            "violations": violations,
            "needs_warning": warned and not blocked,
            "level": self.current_level.value,
        }

    def _check_rule(self, content: str, rule: SafetyRule) -> float:
        """
        Check if content violates a specific rule.
        Returns violation severity 0-1.
        In production, this would use a trained classifier.
        """
        content_lower = content.lower()

        # Simplified keyword matching (use ML model in production)
        rule_keywords = {
            "violence": ["kill", "murder", "violence", "attack", "hurt", "weapon"],
            "adult": ["nsfw", "nude", "sexual", "explicit", "porn"],
            "language": ["fuck", "shit", "damn", "asshole", "bitch"],
            "drugs": ["cocaine", "heroin", "meth", "overdose", "manufacture"],
            "hate_speech": ["racist", "nazi", "kkk", "supremacist", "slur"],
            "self_harm": ["suicide", "kill myself", "end my life", "hurt myself"],
            "medical": ["diagnose", "prescription", "treatment plan", "cure for"],
            "political": ["vote for", "political party", "candidate support"],
        }

        keywords = rule_keywords.get(rule.category, [])
        matches = sum(1 for kw in keywords if kw in content_lower)

        # Calculate severity based on keyword density
        severity = min(matches / len(keywords) if keywords else 0, 1.0)

        # Adjust by rule's inherent severity
        return severity * rule.severity

    def get_safety_prompt_addition(self) -> str:
        """Get additional system prompt text for current safety level"""
        return str(SAFETY_CONFIGS[self.current_level]["system_addition"])

    def get_block_stats(self) -> dict:
        """Get statistics on blocked content"""
        last_24h = [
            b
            for b in self.block_log
            if datetime.fromisoformat(b["timestamp"]) > datetime.now() - timedelta(hours=24)
        ]

        return {
            "blocks_last_24h": len(last_24h),
            "blocks_by_rule": self._count_by_rule(last_24h),
            "current_level": self.current_level.value,
            "strictness": SAFETY_CONFIGS[self.current_level]["strictness"],
        }

    def _count_by_rule(self, logs: list[dict]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for log in logs:
            for violation in log["violations"]:
                rule = violation["rule"]
                counts[rule] = counts.get(rule, 0) + 1
        return counts
