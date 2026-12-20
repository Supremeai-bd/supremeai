"""core/observability/genai_attrs.py — GenAI semantic-convention attribute mapping layer.

Thin, bounded mapping between friendly internal attribute keys and the
OpenTelemetry GenAI semantic-convention (semconv) attribute names, so spans
carry the standard ``gen_ai.*`` vocabulary that trace backends (Grafana,
Langfuse, OTLP collectors) understand.

# বাংলা মন্তব্য: এটি একটি পাতলা (thin) mapping layer — কোনো I/O বা স্টেট নেই।
# allowlist-বহির্ভূত যেকোনো key (prompt/response text, secret, যেকোনো নতুন নাম)
# এখানেই drop হয় — span-এ কখনো পৌঁছায় না (issue #2255-এর কঠোর নিয়ম)।

semconv stability note (issue #2255): the canonical strings below are the
GenAI semconv **Development-stability** names, pinned HERE ONLY. Revalidate
against the OpenTelemetry GenAI semconv spec whenever this file is touched —
Development-stability names may change upstream and this mapping is the
single place to update (DRY: no gen_ai.* literal anywhere else).
"""

from __future__ import annotations

from typing import Any

# বাংলা মন্তব্য: বাউন্ডেড ৮টি attribute-এর mapping — friendly key → semconv ক্যানোনিকাল নাম।
# এই ডিক্ট ছাড়া কোডবেসের অন্য কোথাও gen_ai.* লিটারাল রাখা নিষিদ্ধ (grep reflection pin)।
GENAI_ATTR_MAP: dict[str, str] = {
    "operation": "gen_ai.operation.name",
    "provider": "gen_ai.provider.name",
    "request_model": "gen_ai.request.model",
    "response_model": "gen_ai.response.model",
    "input_tokens": "gen_ai.usage.input_tokens",
    "output_tokens": "gen_ai.usage.output_tokens",
    "conversation_id": "gen_ai.conversation.id",
    "error_type": "error.type",
}

# বাংলা মন্তব্য: allowlist = ম্যাপড ক্যানোনিকাল নামগুলোই (canonical রূপে আসা key-ও এতে পাস হয়)।
GENAI_ALLOWED_KEYS: frozenset[str] = frozenset(GENAI_ATTR_MAP.values())

# বাংলা মন্তব্য: span attribute-এ যেতে পারে কেবল primitive scalar ও তাদের সমসত্ত্ব সিকোয়েন্স —
# nested dict/list (সেখানে prompt বা secret লুকিয়ে থাকতে পারে) drop।
_PRIMITIVE_TYPES = (bool, int, float, str)


def _allowed_value(value: Any) -> bool:
    # বাংলা মন্তব্য: primitive হলে সরাসরি allowed; None/nested container কখনোই নয়।
    if value is None or isinstance(value, (dict, set)):
        return False
    if isinstance(value, _PRIMITIVE_TYPES):
        return True
    if isinstance(value, (list, tuple)):
        return all(isinstance(item, _PRIMITIVE_TYPES) for item in value)
    return False


def map_genai_attributes(attributes: dict[str, Any] | None) -> dict[str, Any]:
    """Map friendly keys to ``gen_ai.*`` semconv names; drop everything outside the allowlist.

    Rules (issue #2255):
    - friendly keys (``GENAI_ATTR_MAP`` keys) are renamed to their canonical name;
    - keys already in canonical form (``GENAI_ALLOWED_KEYS``) pass through unchanged;
    - every other key — prompt/response text, secrets, unknown names — is dropped;
    - values pass through unchanged, except nested/None values which are dropped
      (nested containers are exactly where prompt text or secrets could hide).

    # বাংলা মন্তব্য: None/খালি input → খালি dict (call-site ডিফল্ট অপরিবর্তিত থাকে)।
    """
    if not attributes:
        return {}
    mapped: dict[str, Any] = {}
    for key, value in attributes.items():
        if not isinstance(key, str):
            # বাংলা মন্তব্য: non-string key semconv-এ বৈধ নয় — drop।
            continue
        canonical = GENAI_ATTR_MAP.get(key, key)
        if canonical not in GENAI_ALLOWED_KEYS:
            # বাংলা মন্তব্য: allowlist-বহির্ভূত key — drop (leak-prevention boundary)।
            continue
        if not _allowed_value(value):
            # বাংলা মন্তব্য: nested/None value — drop (secret-আবাস বন্ধ)।
            continue
        if isinstance(value, list):
            mapped[canonical] = tuple(value)
        else:
            mapped[canonical] = value
    return mapped
