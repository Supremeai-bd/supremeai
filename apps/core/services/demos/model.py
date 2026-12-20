"""ডেমো-প্রজেক্টের মডেল ও শেয়ার্ড index.html শেল।

বাংলা: ``DemoProject`` এখানে থাকার কারণ — project-ফাইলগুলো (weather/tasks)
এটাই ইমপোর্ট করে; ``__init__``-এ রাখলে import-চক্র তৈরি হত।
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DemoProject:
    slug: str
    title: str
    summary: str
    files: tuple[tuple[str, str], ...]


_INDEX = (
    "<!DOCTYPE html>\n"
    '<html lang="en">\n<head><meta charset="utf-8" />'
    "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />"
    "<title>__TITLE__</title></head>\n"
    '<body><div id="root"></div></body>\n</html>\n'
).replace("__TITLE__", "SupremeAI Live Preview")
