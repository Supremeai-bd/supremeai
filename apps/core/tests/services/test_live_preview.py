"""Live Preview — build/compile/store/route regression guards.

কেন এই ফাইল
------------
আগে AI কোড দিলে শুধু ফাইল-লিস্ট/zip পাওয়া যেত, "চালিয়ে দেখা" যেত না।
এই টেস্টগুলো সেই ফাঁক আর ফিরে আসতে না দেয়:

* ``build_preview`` — বহু-ফাইল TS/JSX প্রজেক্ট → একক চালু-যোগ্য HTML
  (module linking, default/named import, CSS inline, Tailwind utilities);
* safety limits — traversal/oversize/unknown entry fail-fast, user code
  কখনো সার্ভারে execute হয় না;
* store — LRU/TTL/per-owner cap, source-ক্যাপ;
* routes — capability token দিয়ে public render, auth-হীন বিল্ড 401,
  policy-owned surfaces-এ নিজস্ব CSP/frame নীতি অটুট।

Design: offline, deterministic, zero network (Babel/React CDN শুধু HTML-এ
রেফারেন্স হিসেবে থাকে — এখানে ডাউনলোড হয় না)।
"""

from __future__ import annotations

import json
import re

import pytest

from core.tests.services.preview_fixtures import (  # noqa: F401 — fixture/helpers
    WEATHER_PROJECT,
    _bundled_source,
    built,
)

from core.services.live_preview import (
    PreviewBuildError,
    PreviewFile,
    _strip_ts_types,
    build_preview,
    render_error_page,
)
from core.services.live_preview_store import LivePreviewStore
from core.services.live_preview import _module_link_code
from core.services.preview_demos import DEMOS, build_demo, list_demos
from core.services.tailwind_lite import coverage_report, utilities_to_css




# ── build: structure ────────────────────────────────────────────────────
def test_multi_file_project_bundles_into_one_runnable_document(built):
    html = built.html
    assert html.startswith("<!DOCTYPE html>")
    # entry html-এর <div id="root"> রাখা হয়েছে, module-script বাদ গেছে
    assert '<div id="root">' in html
    assert "src/main.tsx" not in re.sub(r'id="supremeai-preview-source">[\s\S]*</script>', "", html)
    # বান্ডলে প্রতিটি মডিউল একবার, Vite-সদৃশ রেজিস্ট্রি
    source = _bundled_source(html)
    assert source.count('__def("src/App.tsx"') == 1
    assert source.count('__def("src/components/Card.tsx"') == 1
    assert '__req("src/main.tsx")' in source
    # JSX-কম্পাইলার + React pinned (SRI)
    assert "@babel/standalone" in html and "integrity=\"sha384-" in html
    assert "react@18.3.1/umd/react.production.min.js" in html
    assert sorted(built.files) == [
        "index.html",
        "src/App.tsx",
        "src/components/Card.tsx",
        "src/index.css",
        "src/main.tsx",
    ]


def test_module_imports_and_exports_are_linked(built):
    source = _bundled_source(built.html)
    # default import → require().default; named import → destructure
    assert 'require("./components/Card")' in source
    assert "var { useState } = " in source
    assert 'exports["Card"]' in source or "exports.default = Card" in source
    # module syntax আর নেই (Babel-এর আগেই ভাঙা যাবে না)
    assert "import React from 'react'" not in source
    assert "export default function" not in source


def test_css_is_inlined_and_tailwind_utilities_compiled(built):
    html = built.html
    assert "body { margin: 0; background: #0f172a; }" in html  # user css
    assert ".bg-slate-900" in html and ".text-2xl" in html and ".rounded-lg" in html
    assert "cdn.tailwindcss.com" not in html  # offline-safe, no CDN JIT


def test_typescript_annotations_are_stripped_before_runtime():
    src = (
        "type Props = { todo: Todo; onToggle: Handler<number> };\n"
        "interface Extra extends Base { x: number }\n"
        "export function pick<T>(list: Todo[], id: number): { total: number } {\n"
        "  const first: string = list[0]?.title ?? '';\n"
        "  return { total: list.length } as const;\n"
        "}\n"
    )
    out = _strip_ts_types(src)
    assert "interface Extra" not in out and "type Props" not in out
    assert "Todo[]" not in out and "Handler<number>" not in out
    assert "const first: string" not in out and "const first = " in out
    assert "as const" not in out
    assert "list[0]?.title ?? ''" in out  # optional chaining/nullish অক্ষত


def test_error_page_is_escaped_and_readable():
    page = render_error_page("<script>alert(1)</script>")
    assert "&lt;script&gt;" in page and "<script>alert(1)</script>" not in page


# ── build: safety limits ────────────────────────────────────────────────
@pytest.mark.parametrize(
    "path",
    ["../etc/passwd", "/etc/passwd/../x", "src/../../secret.ts", "C:/windows/x.ts"],
)
def test_traversal_paths_are_rejected(path):
    with pytest.raises(PreviewBuildError):
        build_preview([{"path": path, "content": "x"}])


def test_unknown_entry_file_fails_loudly():
    # একটি একক JS ফাইল হলে সেটাই entry (convenience) — কিন্তু একাধিক হলে
    # index.html/App/main ছাড়া কিছু অনুমান করা হয় না।
    with pytest.raises(PreviewBuildError) as exc:
        build_preview(
            [
                {"path": "lib/util.ts", "content": "export const x = 1;"},
                {"path": "lib/other.ts", "content": "export const y = 2;"},
            ]
        )
    assert "entry" in str(exc.value).lower()


def test_oversized_and_blocked_files_fail_fast():
    with pytest.raises(PreviewBuildError):
        build_preview([{"path": "src/main.tsx", "content": "x" * 250_000}])
    with pytest.raises(PreviewBuildError):
        build_preview(
            [
                {"path": "index.html", "content": "<html><body></body></html>"},
                {"path": "src/main.tsx", "content": "console.log(1)"},
                {"path": "scripts/run.sh", "content": "rm -rf /"},
            ]
        )


def test_config_files_are_ignored_not_rejected():
    built = build_preview(
        [
            {"path": "index.html", "content": "<html><body></body></html>"},
            {"path": "src/main.tsx", "content": "console.log(1)"},
            {"path": "package.json", "content": '{"name": "demo"}'},
            {"path": "tsconfig.json", "content": "{}"},
        ]
    )
    assert "package.json" not in built.files
    assert "src/main.tsx" in built.files


def test_too_many_files_rejected():
    files = [{"path": "index.html", "content": "<html><body></body></html>"}]
    files += [{"path": f"src/m{i}.ts", "content": "export const x = 1;"} for i in range(50)]
    with pytest.raises(PreviewBuildError):
        build_preview(files)


def test_bundle_size_cap(monkeypatch):
    # বাংলা: সীমা এখন ``preview.limits``-এ (SSOT) — build ওখান থেকেই পড়ে।
    from core.services.preview import limits as preview_limits

    monkeypatch.setattr(preview_limits, "MAX_BUNDLE_BYTES", 1500)
    with pytest.raises(PreviewBuildError) as exc:
        build_preview(WEATHER_PROJECT)
    assert "limit" in str(exc.value).lower()


# ── static HTML + plain JS path ──────────────────────────────────────────
def test_static_html_gets_no_entry_js_and_still_bundles():
    built = build_preview(
        [{"path": "index.html", "content": "<html><body><h1>Hello</h1></body></html>"}],
        title="Static",
    )
    assert "<h1>Hello</h1>" in built.html
    assert "supremeai-preview-source" not in built.html


def test_plain_javascript_without_jsx_builds():
    built = build_preview(
        [
            {"path": "index.html", "content": "<html><body><div id=\"app\"></div></body></html>"},
            {
                "path": "src/main.js",
                "content": (
                    "const el = document.getElementById('app');\n"
                    "el.textContent = 'hi';\nel.addEventListener('click', () => el.textContent = 'clicked');\n"
                ),
            },
        ]
    )
    assert "el.textContent = 'hi'" in _bundled_source(built.html)


# ── tailwind-lite ───────────────────────────────────────────────────────
def test_tailwind_variants_and_arbitrary_values_compile():
    css = utilities_to_css(
        ["hover:bg-blue-500", "md:flex", "dark:text-white", "-mt-2", "w-[42px]", "grid-cols-3"]
    )
    assert "@media (min-width:768px)" in css
    assert ":hover{background-color:#3b82f6;}" in css
    assert "prefers-color-scheme:dark" in css
    assert "margin-top:-0.5rem" in css
    assert "width:42px" in css
    assert "repeat(3,minmax(0,1fr))" in css


def test_tailwind_coverage_report_is_honest():
    report = coverage_report(["flex", "bg-slate-900", "made-up-class"])
    assert report == {"total": 3, "covered": 2, "missing": 1}
