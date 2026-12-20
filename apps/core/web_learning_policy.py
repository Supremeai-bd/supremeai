"""Phase 3 — Web Learning Allow/Blocklist SSOT.

One policy for web-learning (URL fetch/scrape) allow/block decisions.
Previously SSRF/URL policies were scattered (``url_policy.py``, scraper
SSRF allowlist, app.py allowlist). This module is the consolidated SSOT:
an allow-list and block-list of domains/patterns, env-overridable, fail-closed
(deny when neither list matches and strict mode is on).

Patterns: exact domain (``example.com``) or prefix (``*.example.com``).
Block-list takes precedence over allow-list.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from core.monitoring.logging_config import logger

# ── SSOT defaults ──────────────────────────────────────────────────────────
DEFAULT_ALLOW: list[str] = [
    "docs.python.org",
    "developer.mozilla.org",
    "github.com",
    "raw.githubusercontent.com",
    "api.github.com",
]

DEFAULT_BLOCK: list[str] = [
    # internal / metadata ranges — never fetchable
    "169.254.169.254",  # cloud metadata
    "metadata.google.internal",
    "127.0.0.1",
    "localhost",
    "0.0.0.0",
]


@dataclass
class WebLearningPolicy:
    allow: list[str]
    block: list[str]
    strict: bool  # True: unknown domains denied; False: allowed

    def _matches(self, host: str, patterns: list[str]) -> bool:
        h = host.lower().strip()
        for pat in patterns:
            p = pat.lower().strip()
            if p == h:
                return True
            if p.startswith("*."):
                suffix = p[1:]  # ".example.com"
                if h.endswith(suffix) or h == p[2:]:
                    return True
        return False

    def is_allowed(self, host: str) -> bool:
        """Block-list wins; then allow-list; strict mode decides the rest."""
        if self._matches(host, self.block):
            return False
        if self._matches(host, self.allow):
            return True
        return not self.strict

    def evaluate(self, host: str) -> dict[str, Any]:
        return {
            "host": host,
            "allowed": self.is_allowed(host),
            "blocked": self._matches(host, self.block),
        }


def _parse_csv(env_key: str, default: list[str]) -> list[str]:
    raw = os.environ.get(env_key)
    if not raw:
        return list(default)
    return [p.strip() for p in raw.split(",") if p.strip()]


def load_policy() -> WebLearningPolicy:
    """Build the policy from env overrides or defaults."""
    allow = _parse_csv("WEB_LEARNING_ALLOW", DEFAULT_ALLOW)
    block = _parse_csv("WEB_LEARNING_BLOCK", DEFAULT_BLOCK)
    strict = os.environ.get("WEB_LEARNING_STRICT", "true").strip().lower() in {
        "1", "true", "yes", "on"
    }
    return WebLearningPolicy(allow=allow, block=block, strict=strict)


_POLICY: WebLearningPolicy | None = None


def get_policy() -> WebLearningPolicy:
    global _POLICY
    if _POLICY is None:
        _POLICY = load_policy()
    return _POLICY


def check_url(host: str) -> dict[str, Any]:
    """Evaluate a host against the SSOT policy."""
    return get_policy().evaluate(host)


def refresh_policy() -> None:
    global _POLICY
    _POLICY = load_policy()
    logger.info("[web_learning_policy] refreshed")


__all__ = ["WebLearningPolicy", "load_policy", "get_policy", "check_url", "refresh_policy"]
