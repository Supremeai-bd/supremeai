"""GitHub trending source (#4055).

বাংলা: GitHub API-এ trending endpoint নেই। আগের "real fetch" একটা unofficial
Heroku API (gh-trending-api.herokuapp.com) ডাকত — Heroku free tier 2022-এ বন্ধ
হওয়ার পর থেকে সেটা মৃত, আর যেকোনো error-এ চুপচাপ mock data ফেরত দিত। ফলে
``--no-mock`` রানও আসলে mock দেখাত, অথচ আসল বলে মনে হত।

2026-12-07 (dead-code audit WIRE): real fetch এখন অফিসিয়াল GitHub REST Search API
(``GET /search/repositories``) — "trending" মানে গত ``since`` সময়ে তৈরি হওয়া,
সবচেয়ে বেশি star পাওয়া repo। stdlib ``urllib`` (কোনো নতুন dependency নেই);
``GITHUB_TOKEN`` থাকলে authenticated (৩০ req/min), না থাকলে anonymous (১০)।
``use_mock=False`` হলে ব্যর্থতা ``ScoutFetchError`` হয়ে উপরে ওঠে — mock-এ কখনো
নীরবে ফেরে না।
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta

from ..models import FindingSource, ScoutFinding, make_finding


def fetch_github_trending(
    language: str = "",
    since: str = "daily",
    limit: int = 10,
    use_mock: bool = True,
) -> list[ScoutFinding]:
    """Fetch trending repos from GitHub.

    Args:
        language: filter by language (e.g., "python", "")
        since: "daily", "weekly", "monthly"
        limit: max number of findings
        use_mock: if True, return mock data (prototype); if False, attempt real fetch

    Returns:
        list of ScoutFinding objects
    """
    if use_mock:
        return _mock_trending(limit)

    # No silent mock fallback: a real run that cannot fetch must say so, or its
    # "recommendations" would be the hard-coded mock list dressed up as live.
    try:
        return _fetch_real_trending(language, since, limit)
    except ScoutFetchError:
        raise
    except Exception as exc:  # network/JSON/HTTP errors -> one explicit error type
        raise ScoutFetchError(f"GitHub search fetch failed: {exc}") from exc


class ScoutFetchError(RuntimeError):
    """A real (non-mock) fetch failed — callers must not substitute mock data."""


SEARCH_URL = "https://api.github.com/search/repositories"
_SINCE_DAYS = {"daily": 1, "weekly": 7, "monthly": 30}


def build_search_query(language: str, since: str, now: datetime | None = None) -> str:
    """GitHub search ``q`` for repos created within ``since`` (daily/weekly/monthly)."""
    if since not in _SINCE_DAYS:
        raise ScoutFetchError(f"unknown since={since!r}; expected one of {sorted(_SINCE_DAYS)}")
    created_after = ((now or datetime.now(UTC)) - timedelta(days=_SINCE_DAYS[since])).date()
    query = f"created:>{created_after.isoformat()}"
    if language:
        query += f" language:{language}"
    return query


def _mock_trending(limit: int) -> list[ScoutFinding]:
    """Return mock trending data for prototype/testing."""
    mock_repos = [
        (
            "browser-use/browser-use",
            "AI-agent browser automation",
            117000,
            "python",
            ["ai", "browser", "automation"],
        ),
        (
            "All-Hands-AI/OpenHands",
            "Autonomous coding agent",
            45000,
            "python",
            ["ai", "coding", "agent"],
        ),
        (
            "Cerebras/cerebras-python",
            "Speed-optimized LLM inference",
            5000,
            "python",
            ["llm", "inference", "fast"],
        ),
        (
            "OpenViking/openviking",
            "Hierarchical context for agents",
            2000,
            "python",
            ["context", "memory", "agents"],
        ),
        (
            "agent-reach/agent-reach",
            "Agent discovery platform",
            1500,
            "typescript",
            ["discovery", "agents"],
        ),
        (
            "Memanto/memanto",
            "Memory governance with TTL",
            800,
            "python",
            ["memory", "governance", "ttl"],
        ),
        (
            "duckdb/duckdb",
            "In-process analytics database",
            25000,
            "c++",
            ["analytics", "database", "olap"],
        ),
        (
            "Strata/strata",
            "Layered model staging for local inference",
            600,
            "python",
            ["llm", "local", "vram"],
        ),
    ]
    findings = []
    for repo_name, desc, stars, lang, topics in mock_repos[:limit]:
        findings.append(
            make_finding(
                source=FindingSource.GITHUB_TRENDING,
                repo_name=repo_name,
                repo_url=f"https://github.com/{repo_name}",
                description=desc,
                stars=stars,
                language=lang,
                topics=topics,
            )
        )
    return findings


def _fetch_real_trending(language: str, since: str, limit: int) -> list[ScoutFinding]:
    """Fetch "trending" repos from the official GitHub REST Search API."""
    params = urllib.parse.urlencode({
        "q": build_search_query(language, since),
        "sort": "stars",
        "order": "desc",
        "per_page": max(1, min(int(limit), 100)),
    })
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "supremeai-ecosystem-scout",
    }
    token = (os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{SEARCH_URL}?{params}", headers=headers)  # noqa: S310
    with urllib.request.urlopen(request, timeout=15) as resp:  # noqa: S310  # nosec B310 - fixed https URL
        data = json.loads(resp.read().decode("utf-8"))
    return parse_search_response(data, limit)


def parse_search_response(data: dict, limit: int) -> list[ScoutFinding]:
    """Map a ``/search/repositories`` payload to findings (pure; unit-tested)."""
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ScoutFetchError("GitHub search response has no 'items' list")
    findings = []
    for item in items[:limit]:
        if not isinstance(item, dict) or not item.get("full_name"):
            continue
        findings.append(
            make_finding(
                source=FindingSource.GITHUB_TRENDING,
                repo_name=item["full_name"],
                repo_url=item.get("html_url", ""),
                description=item.get("description") or "",
                stars=int(item.get("stargazers_count") or 0),
                language=(item.get("language") or "").lower(),
                topics=list(item.get("topics") or []),
            )
        )
    return findings
