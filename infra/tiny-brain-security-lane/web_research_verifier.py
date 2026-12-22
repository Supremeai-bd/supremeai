"""Lightweight web-research verifier — "both" mode for the Security Officer.

বাংলা: Tiny Brain security officer যখন internet থেকে data collect করে একটা user requirement
fulfill করতে চায়, তখন এই module verify করে যে collect করা data আসলেই requirement-টা
cover করে কিনা। এটা runtime-এ একটা verifier capability হিসেবে ইউজ হতে পারে।

- Requirement keyword coverage: requirement-এর মূল শব্দগুলো collected sources-এ আছে কিনা।
- Source safety: প্রতিটি source URL Web Learning Policy allow/block-এর আওতায় কি না
  (metadata IPs / localhost ব্লক; unknown strict mode-এ deny)।
- Evidence sufficiency: coverage ratio threshold।

stdlib only (no network). CLI:
  python infra/tiny-brain-security-lane/web_research_verifier.py \
      --requirement "block cloud metadata endpoints" \
      --sources '[{"url":"https://github.com/...","text":"..."}]'
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any
from urllib.parse import urlsplit

# Mirror apps/core/web_learning_policy.py defaults (fail-closed).
DEFAULT_ALLOW = {
    "docs.python.org", "developer.mozilla.org", "github.com",
    "raw.githubusercontent.com", "api.github.com",
}
BLOCK_HOSTS = {
    "169.254.169.254", "metadata.google.internal", "127.0.0.1",
    "localhost", "0.0.0.0",
}


def _is_blocked(host: str) -> bool:
    h = host.lower().strip()
    if h in BLOCK_HOSTS:
        return True
    if re.match(r"^(169\.254\.169\.|10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)", h):
        return True
    return False


def check_source(url: str, strict: bool = True) -> dict[str, Any]:
    host = (urlsplit(url).hostname or "").lower().strip()
    if _is_blocked(host):
        return {"url": url, "host": host, "allowed": False, "reason": "blocklist"}
    if host in DEFAULT_ALLOW:
        return {"url": url, "host": host, "allowed": True, "reason": "allowlist"}
    return {"url": url, "host": host, "allowed": not strict, "reason": "strict-unknown"}


def _tokens(text: str) -> set[str]:
    # Bangla/Banglish/English word + 4-char+ tokens.
    return {t.lower() for t in re.findall(r"[0-9a-z\u0980-\u09ff]{4,}", text.casefold())}


def verify_requirement(requirement: str, sources: list[dict[str, Any]], strict: bool = True) -> dict[str, Any]:
    req_tokens = _tokens(requirement)
    # Drop ultra-common words so coverage is meaningful.
    stop = {"that", "this", "from", "with", "have", "does", "our", "the", "and", "for"}
    req_tokens -= stop

    combined = " ".join(s.get("text", "") for s in sources)
    src_tokens = _tokens(combined)

    satisfied = sorted(req_tokens & src_tokens)
    missing = sorted(req_tokens - src_tokens)
    coverage = (len(satisfied) / len(req_tokens)) if req_tokens else 0.0

    source_checks = [check_source(s.get("url", ""), strict) for s in sources]
    blocked = [c for c in source_checks if not c["allowed"]]

    verdict = "fulfilled" if (coverage >= 0.6 and not blocked) else (
        "partial" if coverage > 0 else "unverified"
    )
    return {
        "requirement": requirement,
        "requirement_tokens": sorted(req_tokens),
        "satisfied_keywords": satisfied,
        "missing_keywords": missing,
        "coverage_ratio": round(coverage, 4),
        "sources_checked": len(sources),
        "sources_blocked": len(blocked),
        "source_checks": source_checks,
        "verdict": verdict,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify web research fulfills a requirement")
    parser.add_argument("--requirement", required=True)
    parser.add_argument("--sources", required=True, help="JSON list of {url, text}")
    parser.add_argument("--strict", action="store_true", default=True)
    parser.add_argument("--no-strict", dest="strict", action="store_false")
    args = parser.parse_args(argv)
    sources = json.loads(args.sources)
    result = verify_requirement(args.requirement, sources, args.strict)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["verdict"] != "unverified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
