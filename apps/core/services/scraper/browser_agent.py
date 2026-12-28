"""বাংলা মন্তব্য (#2226 D2): canonical = `browser/browser_agent.py` — re-export shim।

আগে এখানে হুবহু একটি কপি ছিল (D2 pair-এর ৩২০ L); এখন একটাই body (browser/,
standalone microservice-ও সেটিই পড়ে)। import path অক্ষুণ্ণ:
`from services.scraper.browser_agent import BrowserAgent, BrowseRequest` একই
অবজেক্ট পায়। canonical-এ monorepo-first import chain (core.human_behavior,
core logger) + patchright-first (#1997) — আগের core copy-এর সব আচরণ রক্ষিত।
"""

# বাংলা মন্তব্য (audit 2026-12-28 wildcard elimination): explicit names only;
# the wildcard transitively re-exported os/BaseModel/asyncio etc., which no
# consumer imports through this shim (AST-verified across apps/tests/ops).
from browser.browser_agent import (  # noqa: F401
    BrowserAgent,
    BrowseRequest,
    HumanBehaviorSimulators,
    WebScraper,
    is_safe_url_resolved,
)

__all__ = ["BrowserAgent", "BrowseRequest"]
