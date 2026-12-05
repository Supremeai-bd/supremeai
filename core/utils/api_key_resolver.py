"""Centralized resolver for numbered API key variants (failover/rotation).

Infisical exports every vault secret as a flat env var, so a multi-key API pool
is stored as GEMINI_API_KEY, GEMINI_API_KEY_2, GEMINI_API_KEY_3, … (plus comma
pools such as GROQ_API_KEYS). The ``iter_*`` helpers let a caller walk EVERY key
in the pool and fail over until one is valid, instead of giving up after the
base key.
"""
import os

# .env.example documents numbered pools up to _12 (GEMINI_API_KEY_12); keep
# discovery in sync so "check every key" actually reaches the last slot.
MAX_NUMBERED_KEY_INDEX = 12


def iter_numbered_keys(base: str, max_n: int = MAX_NUMBERED_KEY_INDEX) -> list[tuple[str, str]]:
    """Return (env_name, value) pairs for base and base_1..base_max_n, in order.

    Values are whitespace-stripped; duplicate values across slots are removed so
    a caller never retries the same key under a different env name.
    """
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    # বাংলা মন্তব্য (free-tier idle audit): আগে _1 স্লট বাদ পড়ত (range(2, …)), অথচ
    # llm_gateway/registry.py (_1.._14) ও gateway/provider_chain.py (যেকোনো suffix) _1 পড়ে।
    # ফলে শুধু `<BASE>_1` নামে রাখা key (যেমন GITHUB_MODELS_API_KEY_1) এই resolver-এ
    # অদৃশ্য — প্রভিশন করা free key অব্যবহৃত পড়ে থাকত। dedupe থাকায় base==_1 হলেও দ্বিগুণ হয় না।
    for name in [base] + [f"{base}_{i}" for i in range(1, max_n + 1)]:
        val = os.environ.get(name, "").strip()
        if val and val not in seen:
            pairs.append((name, val))
            seen.add(val)
    return pairs


def resolve_numbered_key(base: str, max_n: int = MAX_NUMBERED_KEY_INDEX) -> str | None:
    """Return the first non-empty value among base and base_1..base_max_n."""
    for _, val in iter_numbered_keys(base, max_n):
        return val
    return None


def iter_key_with_aliases(
    base: str, aliases: list[str], max_n: int = MAX_NUMBERED_KEY_INDEX
) -> list[tuple[str, str]]:
    """Iterate base + numbered variants, then each alias + its numbered variants.

    Values are deduped across the whole alias chain.
    """
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name in [base] + list(aliases):
        for env_name, val in iter_numbered_keys(name, max_n):
            if val not in seen:
                pairs.append((env_name, val))
                seen.add(val)
    return pairs


def resolve_key_with_aliases(base: str, aliases: list[str], max_n: int = MAX_NUMBERED_KEY_INDEX) -> str | None:
    """Try base, its numbered variants, then explicit aliases (and their numbered variants)."""
    for _, val in iter_key_with_aliases(base, aliases, max_n):
        return val
    return None


# ── K1.2 unified-first LLM route (owner unified-key plan, chat 2026-11-30) ───

#: The single unified key: one valid SUPREMEAI_API_KEY (+limit) runs the whole
#: system — gateway webhook ingest, alert ingest, core service lane and now the
#: CI evaluators' LLM calls (progressive cutover, W1a-style).
UNIFIED_TOKEN_ENV = "SUPREMEAI_API_KEY"


def unified_llm_route(max_n: int = MAX_NUMBERED_KEY_INDEX) -> tuple[str, str] | None:
    """Return ``(endpoint, token)`` for the unified LLM lane, or ``None``.

    বাংলা: CI-স্ক্রিপ্টগুলো আজ প্রতিটি প্রোভাইডারের raw কী সরাসরি ডাকে (GROQ_API_KEY
    …)। K1.2-র শেষ-অবস্থা: GitHub secrets-এ শুধু SUPREMEAI_API_KEY — CI প্ল্যাটফর্মের
    OpenAI-compatible লেন ডাকে, আসল provider কী-গুলো চোকপয়েন্টে (gateway pool /
    core cascade) থাকে। Progressive cutover (W1a প্যাটার্ন):

    - ``SUPREMEAI_API_KEY`` (numbered সহ) + endpoint সেট থাকলে → রিটার্ন
      ``(endpoint, token)`` — কলার unified লেন আগে চেষ্টা করবে;
    - endpoint = ``SUPREMEAI_LLM_ENDPOINT``, না থাকলে ``SUPREMEAI_CORE_URL`` +
      ``/v1/chat/completions``;
    - দুটোর যেকোনো একটা অনুপস্থিত → ``None`` — কলার legacy provider-key পথেই যাবে
      (আজকের আচরণ byte-সমতুল্য; কোনো লাইন ভাঙে না)।
    """
    token = resolve_numbered_key(UNIFIED_TOKEN_ENV, max_n)
    endpoint = os.environ.get("SUPREMEAI_LLM_ENDPOINT", "").strip()
    if not endpoint and token:
        core = os.environ.get("SUPREMEAI_CORE_URL", "").strip().rstrip("/")
        if core:
            endpoint = f"{core}/v1/chat/completions"
    if endpoint and token:
        return endpoint, token
    return None
