"""Built-in Live Preview demos — a real, runnable gallery with zero setup.

বাংলা মন্তব্য
==============
``/api/v1/preview/demo/<slug>`` হিট করলেই সত্যিকারের চলমান অ্যাপ খুলে যায়
(স্টুডিও-সহ)। auth ছাড়াই চলে (read-only), CDN/API-key ছাড়াই (Open-Meteo)।
নতুন ডেমো = ``demos/<slug>.py``-এ একটি ``DemoProject`` + নিচের রেজিস্ট্রিতে
একটি লাইন।
"""

from __future__ import annotations

from core.services.demos.model import DemoProject, _INDEX  # noqa: F401 — public surface
from core.services.demos.tasks import TASKS_PROJECT
from core.services.demos.weather import WEATHER_PROJECT
from core.services.live_preview import PreviewFile, build_preview


DEMOS: dict[str, DemoProject] = {
    "weather": WEATHER_PROJECT,
    "tasks": TASKS_PROJECT,
}


def list_demos() -> list[dict[str, str]]:
    return [
        {"slug": d.slug, "title": d.title, "summary": d.summary, "url": f"/api/v1/preview/demo/{d.slug}"}
        for d in DEMOS.values()
    ]


def build_demo(slug: str):
    """Build a demo into a ready-to-serve bundle (raises KeyError/PreviewBuildError)."""
    demo = DEMOS[slug]
    files = [PreviewFile(path=path, content=content) for path, content in demo.files]
    built = build_preview(files, title=demo.title)
    return demo, built, files


__all__ = ["DEMOS", "DemoProject", "build_demo", "list_demos"]
