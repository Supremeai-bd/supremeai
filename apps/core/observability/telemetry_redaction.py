"""Consent-based telemetry + mandatory redaction seam।

DeepSeek Harness-এর telemetry নীতির নিজস্ব বাস্তবায়ন:
  - business layer শুধু semantic event নাম/সংখ্যা পাঠায়
  - মাঝখানে বাধ্যতামূলক redaction seam secret/PII মুছে দেয় (transport কখনো কাঁচা পায় না)
  - consent না থাকলে event transport-এ যায়ই না

SupremeAI-এ বাস্তব জায়গা: apps/core/observability/ (#1273 privacy মানের সাথে)।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক, default OFF) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_TELEMETRY_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").lower() in ("1", "true", "yes")

import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------- redaction seam
_SECRET_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*[:=]\s*\S+"), r"\1=[REDACTED]"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[REDACTED_EMAIL]"),
    (re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])"), "[REDACTED_IP]"),
]


def redact_text(text: str) -> str:
    out = text
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def redact_value(value):
    """Nested dict/list/str value গভীরে redaction।"""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: redact_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(v) for v in value]
    return value


# ---------------------------------------------------------------- consent + transport
@dataclass
class TelemetryEvent:
    name: str
    properties: dict = field(default_factory=dict)


class ConsentManager:
    def __init__(self, opt_in: bool = False):
        self._opt_in = opt_in
        self._categories: dict[str, bool] = {}

    def set_opt_in(self, value: bool) -> None:
        self._opt_in = value

    def set_category(self, category: str, allowed: bool) -> None:
        self._categories[category] = allowed

    def allowed(self, category: str = "usage") -> bool:
        if not self._opt_in:
            return False
        return self._categories.get(category, True)


class InMemoryTransport:
    """Test/local collector — production-এ OTLP/HTTP transport একই interface-এ।"""

    def __init__(self):
        self.events: list[TelemetryEvent] = []

    def send(self, event: TelemetryEvent) -> None:
        self.events.append(event)


class TelemetryPipeline:
    """business -> [consent gate] -> [redaction seam] -> transport"""

    def __init__(self, consent: ConsentManager, transport):
        self.consent = consent
        self.transport = transport
        self.dropped_count = 0

    def emit(self, name: str, properties: dict | None = None, category: str = "usage") -> bool:
        if not self.consent.allowed(category):
            self.dropped_count += 1
            return False
        safe = TelemetryEvent(name=name, properties=redact_value(dict(properties or {})))
        self.transport.send(safe)
        return True
