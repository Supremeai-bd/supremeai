"""Weather ডেমো — ফাইলগুলো ভাগ করা (এক TSX ফাইল ৩৩০+ লাইনের monolith হতো না)।"""

from __future__ import annotations

from core.services.demos.weather.app import _WEATHER_APP
from core.services.demos.weather.shell import (
    _WEATHER_CSS,
    _WEATHER_MAIN,
    _WEATHER_PRELUDE,
)
from core.services.demos.model import DemoProject, _INDEX

WEATHER_PROJECT = DemoProject(
    slug="weather",
    title="Weather app",
    summary="শহর সার্চ + ৫ দিনের পূর্বাভাস — React + TSX, Open-Meteo, কোনো API key নেই।",
    files=(
        ("index.html", _INDEX),
        ("src/main.tsx", _WEATHER_MAIN),
        ("src/types.ts", _WEATHER_PRELUDE),
        ("src/App.tsx", _WEATHER_APP),
        ("src/index.css", _WEATHER_CSS),
    ),
)

__all__ = ["WEATHER_PROJECT"]
