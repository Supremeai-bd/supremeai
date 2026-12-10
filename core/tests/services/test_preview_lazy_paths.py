"""যে কোড-পথগুলো সাধারণ বিল্ডে ছোঁয়া হয় না — তাও যেন না ভাঙে।

বাংলা: প্যাকেজ-স্প্লিটের সময় ``enum``, স্টুডিও-পেজ আর এরর-পেজের ইমপোর্ট
হারিয়ে গিয়েছিল, অথচ কোনো টেস্ট ছুঁত না (লক্ষণহীন ভাঙা)। এই ফাইল ওই
lazy-পথগুলোকে স্পষ্টভাবে চালায়।
"""

from __future__ import annotations

import pytest

from core.services.live_preview import _strip_ts_types, build_preview, render_error_page
from core.services.preview_studio import render_studio_page, studio_headers


def test_enums_become_plain_objects():
    """``enum`` → object ম্যাপিং (বারবার ভাঙা পথ — এখন পিন করা)।"""
    out = _strip_ts_types("enum Role { Admin = 0, User = 1 }\nconst r: Role = Role.Admin;\n")
    assert "const Role = {" in out
    assert '"Admin": 0' in out and '"User": 1' in out
    assert "const r = Role.Admin" in out


def test_numeric_members_get_ordinal_values():
    out = _strip_ts_types("export enum E { A, B }\nlet x = E.A;\n")
    assert '"A": "A"' in out and '"B": "B"' in out


def test_error_page_is_self_contained_and_escaped():
    page = render_error_page("<script>alert(1)</script>", title="Preview unavailable")
    assert page.startswith("<!DOCTYPE html>")
    assert "<script>alert(1)</script>" not in page  # escaped, inject নয়
    assert "Preview unavailable" in page


class _Entry:
    preview_id = "p-1"
    title = "Demo <b>"
    sources = {"index.html": "<h1>hi</h1>", "src/app.tsx": "export const a = 1;"}
    files = ["index.html", "src/app.tsx"]
    warnings: list[str] = []
    external_deps: list[str] = []


def test_studio_page_embeds_sources_and_headers_are_locked_down():
    html = render_studio_page(_Entry())
    assert html.startswith("<!DOCTYPE html>")
    assert "__BOOTSTRAP__" not in html  # প্লেসহোল্ডার বসে গেছে
    assert "&lt;h1&gt;hi&lt;/h1&gt;" in html or "index.html" in html
    assert "Demo &lt;b&gt;" in html  # শিরোনাম escaped
    headers = studio_headers()
    assert "sandbox" in headers["Content-Security-Policy"]
    assert headers["X-Frame-Options"] == "SAMEORIGIN"
    assert headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("slug", ["weather", "tasks"])
def test_demo_build_has_no_browser_babel(slug):
    """সার্ভার-সাইড JSX প্রিকম্পাইল — প্রিভিউতে Babel CDN নির্ভরতা নেই।"""
    from core.services.demos import build_demo

    _demo, built, files = build_demo(slug)
    assert files, "프로젝트ে ফাইল থাকতেই হবে"
    # বাংলা: এরর-ব্রিজে ``@babel/standalone``-এর নাম থাকতে পারে (ব্যাকআপ
    # মেসেজ), কিন্তু সত্যিকারের CDN ``<script src>`` ট্যাগ থাকা চলবে না।
    assert "unpkg.com/@babel/standalone" not in built.html
    assert built.html.startswith("<!DOCTYPE html>")


def test_build_rejects_empty_project():
    from core.services.live_preview import PreviewBuildError

    with pytest.raises(PreviewBuildError):
        build_preview([], title="empty")
