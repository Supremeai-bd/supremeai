"""বাংলা মন্তব্য (#2226 D3): canonical = `browser/web_scraper.py` — এখান থেকে re-export।

আগে এখানে হুবহু একটি কপি ছিল (D2/D3 pair-এর অংশ); এখন একটাই body (browser/,
standalone microservice-ও সেটিই পড়ে)। import path অক্ষুণ্ণ:
`from services.scraper.web_scraper import WebScraper` ও
`from core.services.scraper.web_scraper import WebScraper` দুটোই একই ক্লাস পায়।
"""

from browser.web_scraper import *  # noqa: F401,F403  (httpx/bs4 সহ পুরো namespace)
from browser.web_scraper import (  # noqa: F401
    WebScraper,
    _is_known_threat,
    _is_safe_to_fetch,
    is_safe_url,
    is_safe_url_resolved,
    screen_page,
    summarize_screen,
)

__all__ = ["WebScraper", "_is_safe_to_fetch", "_is_known_threat"]
