"""ইমপোর্ট/এক্সপোর্ট লিংকিং, TS-আকৃতি আর ডেমো-গ্যালারির রিগ্রেশন-গার্ড।

বাংলা: ``build_preview``-এর *বান্ডল-আউটপুট* (কোন নাম বেঁধেছে, কোন টাইপ-বডি
থেকে গেছে, ডেমো সত্যিই রেন্ডার-যোগ্য কি না) এখানে যাচাই হয় — safety-limit
ও কাঠামো-টেস্ট আলাদা ফাইলে (``test_live_preview.py``)।
"""

from __future__ import annotations

import json
import re

import pytest

from core.services.live_preview import (
    PreviewBuildError,
    PreviewFile,
    _module_link_code,
    _strip_ts_types,
    build_preview,
    render_error_page,
)
from core.services.demos import DEMOS, build_demo, list_demos
from core.tests.services.preview_fixtures import (  # noqa: F401 — fixture/helpers
    WEATHER_PROJECT,
    _bundled_source,
    built,
)

# ── real-world TS shapes (এই প্যাটার্নগুলোই আসল ইউজার-কোডে থাকে) ─────────
def test_object_type_annotations_and_generics_survive():
    src = (
        "const CITIES: { name: string; lat: number }[] = [{ name: 'Dhaka', lat: 23.8 }];\n"
        "const MAP: Record<number, { label: string; icon: string }> = { 0: { label: 'x', icon: 'y' } };\n"
        "const handler: (a: number) => void = (a) => console.log(a);\n"
        "let opts: { a?: string } | null = null;\n"
        "for (let i: number = 0; i < 3; i++) {}\n"
        "function f(a: string, b: number = 2): number { return 1; }\n"
    )
    out = _strip_ts_types(src)
    assert "const CITIES = [" in out and "lat: number" not in out
    assert "Record<number" not in out
    assert "const handler = (a) =>" in out
    assert "let opts = null" in out
    assert "for (let i = 0; i < 3; i++)" in out
    assert "function f(a, b= 2)" in out.replace("b = 2", "b= 2")


def test_css_import_stub_prevents_runtime_warning(built):
    source = _bundled_source(built.html)
    assert '__def("src/index.css", function () { return {}; });' in source
    # main.tsx-এর require("./index.css") আর "module not available" দেবে না
    assert 'require("./index.css")' in source


def test_circular_imports_do_not_hang_or_duplicate():
    files = {
        "index.html": PreviewFile(path="index.html", content="<html><body></body></html>"),
        "src/main.tsx": PreviewFile(
            path="src/main.tsx",
            content="import { a } from './a';\nconsole.log(a);\n",
        ),
        "src/a.ts": PreviewFile(path="src/a.ts", content="import { b } from './b';\nexport const a = 1;\n"),
        "src/b.ts": PreviewFile(path="src/b.ts", content="import { a } from './a';\nexport const b = 2;\n"),
    }
    js, css, warnings = _module_link_code("src/main.tsx", files)
    assert js.count('__def("src/a.ts"') == 1
    assert js.count('__def("src/b.ts"') == 1
    assert css == ""


def test_missing_import_is_reported_not_fatal():
    files = {
        "src/main.tsx": PreviewFile(
            path="src/main.tsx",
            content="import Thing from './nope';\nconsole.log(Thing);\n",
        )
    }
    js, _css, warnings = _module_link_code("src/main.tsx", files)
    assert any("./nope" in w for w in warnings)
    assert "__req(\"src/main.tsx\")" in js


# ── built-in demo gallery ───────────────────────────────────────────────
@pytest.mark.parametrize("slug", sorted(DEMOS))
def test_every_demo_builds_and_uses_real_react(slug):
    demo, built, files = build_demo(slug)
    assert built.files and built.external_deps == ["react"]
    source = _bundled_source(built.html)
    for path, _content in demo.files:
        if path.endswith((".tsx", ".ts")) and not path.endswith("main.tsx"):
            assert f'__def("{path}"' in source
    assert "createRoot(document.getElementById('root')!)" not in built.html  # stripped


def test_demo_listing_is_linkable_without_auth():
    listing = list_demos()
    assert {d["slug"] for d in listing} == set(DEMOS)
    assert all(d["url"].startswith("/api/v1/preview/demo/") for d in listing)
