"""Regression guard for apps/browser/Dockerfile layout & bs4 dependency (Audit P1 #1 / P3 #16)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_browser_dockerfile_requirements_and_bs4() -> None:
    dockerfile = (ROOT / "apps" / "browser" / "Dockerfile").read_text(encoding="utf-8")
    reqs = (ROOT / "apps" / "browser" / "requirements.txt").read_text(encoding="utf-8")
    assert "COPY requirements.txt ./" in dockerfile
    assert "beautifulsoup4==" in reqs, "apps/browser/requirements.txt must pin beautifulsoup4 for web_scraper.py"
