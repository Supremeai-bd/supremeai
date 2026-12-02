"""`ScrapeRequest` × 4 — four distinct `/scrape`-shaped request bodies (#1102).

Four modules declared `ScrapeRequest` for four different HTTP endpoints:

    browser/request_models.py                 the standalone browser/scraper
                                                relay's POST /scrape body —
                                                already hardened (extra=
                                                'forbid', bounded fields)
    core/services/scraper/main.py              the OTHER standalone scraper
                                                microservice's POST /scrape
                                                body — byte-identical class
                                                body to the embedded one below
                                                before this fix, and just as
                                                unbounded
    core/api/routes/scraper.py                 the embedded backend's direct
                                                /scrape route (same shape as
                                                the microservice above)
    core/api/routes/browser/_scraping.py       the embedded backend's NEWER
                                                proxy-to-microservice route —
                                                a narrower body (url only, no
                                                extraction_prompt)

None share an implementation or even an identical field set (the proxy route
has no `extraction_prompt`), so none are merged — each kept its own shape,
renamed for the endpoint it belongs to. The first module was already bounded
(`min_length`/`max_length` on every field); the other three accepted unbounded
strings. That gap is closed here, not just the name collision.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "tests", "generated"}

RENAMED = {
    "browser/request_models.py": "BrowserServiceScrapeRequest",
    "core/services/scraper/main.py": "ScraperMicroserviceRequest",
    "core/api/routes/scraper.py": "EmbeddedScraperRequest",
    "core/api/routes/browser/_scraping.py": "BrowserProxyScrapeRequest",
}


def _classes(rel: str) -> set[str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}


@pytest.mark.tier1
def test_scrape_request_is_declared_nowhere_any_more():
    found = []
    for path in ROOT.rglob("*.py"):
        if any(p in SKIP_PARTS for p in path.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "ScrapeRequest":
                found.append(str(path.relative_to(ROOT)))
    assert found == [], f"ScrapeRequest declared again in {found}"


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", sorted(RENAMED.items()))
def test_each_endpoint_has_its_own_name(rel, name):
    classes = _classes(rel)
    assert name in classes, f"{name} missing from {rel}"
    assert "ScrapeRequest" not in classes, f"{rel} still declares a bare ScrapeRequest"


@pytest.mark.tier1
def test_the_four_names_are_distinct():
    assert len(set(RENAMED.values())) == 4


@pytest.mark.tier1
@pytest.mark.parametrize("rel", [
    "core/services/scraper/main.py",
    "core/api/routes/scraper.py",
    "core/api/routes/browser/_scraping.py",
])
def test_every_formerly_unbounded_request_now_bounds_its_url(rel):
    """These three accepted an unbounded `url: str` before this fix."""
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert "max_length=2048" in src, f"{rel} url field is still unbounded"


@pytest.mark.tier1
@pytest.mark.parametrize("rel", [
    "core/services/scraper/main.py",
    "core/api/routes/scraper.py",
])
def test_the_two_extraction_prompt_requests_bound_it_too(rel):
    """The proxy route (_scraping.py) has no extraction_prompt field at all —
    that's its real shape, not a gap — so only these two are checked here."""
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert "max_length=20_000" in src, f"{rel} extraction_prompt is still unbounded"


@pytest.mark.tier1
def test_the_proxy_route_still_has_no_extraction_prompt_field():
    """Confirms the shape difference is real, not an oversight this test should
    have flagged as a missing field."""
    tree = ast.parse((ROOT / "core/api/routes/browser/_scraping.py").read_text(encoding="utf-8"))
    cls = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "BrowserProxyScrapeRequest")
    field_names = {t.target.id for t in cls.body if isinstance(t, ast.AnnAssign) and isinstance(t.target, ast.Name)}
    assert field_names == {"url"}, f"BrowserProxyScrapeRequest's fields changed: {field_names}"


@pytest.mark.tier1
def test_the_handler_signatures_were_updated_not_just_the_declarations():
    """A rename that only touches the class statement and leaves the FastAPI
    handler's type hint on the old name would still work at runtime (FastAPI
    resolves by the bound name in scope) but would be misleading to read."""
    scraper_src = (ROOT / "core/api/routes/scraper.py").read_text(encoding="utf-8")
    assert "async def scrape(request: EmbeddedScraperRequest" in scraper_src

    micro_src = (ROOT / "core/services/scraper/main.py").read_text(encoding="utf-8")
    assert "async def scrape(request: ScraperMicroserviceRequest" in micro_src

    proxy_src = (ROOT / "core/api/routes/browser/_scraping.py").read_text(encoding="utf-8")
    assert "async def scrape(request: BrowserProxyScrapeRequest" in proxy_src


@pytest.mark.tier1
def test_the_two_reexport_points_use_the_new_name():
    for rel in ["core/api/routes/browser/__init__.py", "gateway/routes/browser/__init__.py"]:
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "BrowserProxyScrapeRequest" in src, f"{rel} does not re-export the renamed class"
        assert "ScrapeRequest" not in src.replace("BrowserProxyScrapeRequest", ""), (
            f"{rel} still mentions the old bare name"
        )


@pytest.mark.tier1
def test_the_standalone_relay_consumer_was_updated():
    """browser/main.py reaches this class through a dual-path import
    (top-level `request_models` for the standalone deployment layout, or
    `browser.request_models` in the monorepo) — both are the same file, so a
    rename here is a plain identifier rename, not a fallback-pair sync."""
    src = (ROOT / "browser/main.py").read_text(encoding="utf-8")
    assert "BrowserServiceScrapeRequest" in src
    assert "ScrapeRequest" not in src.replace("BrowserServiceScrapeRequest", "")
