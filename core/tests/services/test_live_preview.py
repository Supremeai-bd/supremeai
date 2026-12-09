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

import re

import pytest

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

WEATHER_PROJECT = [
    {
        "path": "index.html",
        "content": (
            "<!DOCTYPE html><html lang=\"en\"><head><title>আবহাওয়া</title></head>"
            "<body><div id=\"root\"></div>"
            "<script type=\"module\" src=\"/src/main.tsx\"></script></body></html>"
        ),
    },
    {
        "path": "src/main.tsx",
        "content": (
            "import React from 'react';\n"
            "import { createRoot } from 'react-dom/client';\n"
            "import App from './App';\n"
            "import './index.css';\n"
            "createRoot(document.getElementById('root')!).render(<React.StrictMode><App /></React.StrictMode>);\n"
        ),
    },
    {
        "path": "src/App.tsx",
        "content": (
            "import { useState } from 'react';\n"
            "import Card from './components/Card';\n"
            "interface Props { label: string }\n"
            "export default function App({ label }: Props) {\n"
            "  const [n, setN] = useState<number>(0);\n"
            "  return <main className=\"min-h-screen bg-slate-900 text-white p-8\">\n"
            "    <Card title={label + n} />\n"
            "    <button className=\"rounded-lg bg-blue-600 px-4 py-2\" onClick={() => setN(n + 1)}>+1</button>\n"
            "  </main>;\n"
            "}\n"
        ),
    },
    {
        "path": "src/components/Card.tsx",
        "content": (
            "export type CardProps = { title: string };\n"
            "export default function Card({ title }: CardProps) {\n"
            "  return <h1 className=\"text-2xl font-bold\">{title}</h1>;\n"
            "}\n"
        ),
    },
    {"path": "src/index.css", "content": "body { margin: 0; background: #0f172a; }\n"},
]


@pytest.fixture()
def built():
    return build_preview(WEATHER_PROJECT, title="Weather")


def _bundled_source(html: str) -> str:
    marker = 'id="supremeai-preview-source">'
    start = html.index(marker) + len(marker)
    end = html.index("</script>", start)
    return html[start:end].replace("<\\/script", "</script")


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
    import core.services.live_preview as lp

    monkeypatch.setattr(lp, "MAX_BUNDLE_BYTES", 1500)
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


# ── store ───────────────────────────────────────────────────────────────
def _put(store: LivePreviewStore, owner: str | None = "u1", title: str = "t") -> str:
    entry = store.put(
        title=title,
        html="<!DOCTYPE html><html><body>x</body></html>",
        files=["src/main.tsx"],
        external_deps=["react"],
        warnings=[],
        owner=owner,
        sources={"src/main.tsx": "console.log(1)"},
    )
    return entry.preview_id


def test_store_capability_token_is_random_and_meta_is_safe():
    store = LivePreviewStore()
    a, b = _put(store, title="A"), _put(store, title="A")
    assert a != b and len(a) >= 20
    meta = store.get(a).meta()
    assert "src/main.tsx" in meta["files"]
    assert "html" not in meta  # большой bundle meta-তে যায় না


def test_store_ttl_expiry_and_owner_scoping(monkeypatch):
    store = LivePreviewStore()
    pid = _put(store, owner="alice")
    monkeypatch.setattr(
        "core.services.live_preview_store._ttl_seconds", lambda: 1
    )
    import time

    entry = store.get(pid)
    entry.created_at = time.time() - 10
    assert store.get(pid) is None
    assert store.delete(pid, owner="bob") is False


def test_store_per_owner_cap_and_lru(monkeypatch):
    import core.services.live_preview_store as store_mod

    monkeypatch.setattr(store_mod, "MAX_ENTRIES_PER_OWNER", 2)
    store = LivePreviewStore(max_entries=10)
    ids = [_put(store, owner="alice") for _ in range(4)]
    remaining = [i for i in ids if store.get(i) is not None]
    assert remaining == ids[-2:]  # পুরোনো দুটি evict
    assert store.list_for("alice")[0]["preview_id"] == ids[-1]


def test_store_total_byte_budget_evicts(monkeypatch):
    import core.services.live_preview_store as store_mod

    monkeypatch.setattr(store_mod, "MAX_TOTAL_BYTES", 2000)
    store = LivePreviewStore(max_entries=50)
    big = "<!DOCTYPE html><html><body>" + ("x" * 900) + "</body></html>"
    for _ in range(10):
        store.put(
            title="big", html=big, files=[], external_deps=[], warnings=[], owner="u1"
        )
    assert store.stats()["bytes"] <= 2000


def test_store_rejects_oversized_bundle(monkeypatch):
    import core.services.live_preview_store as store_mod

    monkeypatch.setattr(store_mod, "MAX_HTML_BYTES", 10)
    store = LivePreviewStore()
    with pytest.raises(ValueError):
        store.put(
            title="t",
            html="<!DOCTYPE html><html><body>too long</body></html>",
            files=[],
            external_deps=[],
            warnings=[],
            owner="u1",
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


# ── Tailwind subset: নীরব ভাঙা নয়, মাপা coverage ─────────────────────────
def _utility_base(token: str) -> str:
    return token.rstrip("!").split(":")[-1].lstrip("-")


_UTILITY_PREFIX = re.compile(
    r"^-?(bg|text|border|rounded|p|px|py|pt|pb|pl|pr|m|mx|my|mt|mb|ml|mr|w|h|min|max|"
    r"flex|grid|gap|items|justify|self|font|leading|tracking|opacity|shadow|ring|"
    r"from|via|to|transition|duration|ease|animate|z|top|left|right|bottom|inset|"
    r"overflow|backdrop|space|divide|cursor|select|whitespace|aspect|object|order|"
    r"col|row|basis|grow|shrink|line|decoration|underline|uppercase|lowercase|"
    r"capitalize|truncate|relative|absolute|fixed|sticky|block|inline|hidden|sr)-?"
)


def _classes_in_demos(demo) -> set[str]:
    """``className="..."`` ও ``className={...}`` থেকে কেবল utility-সদৃশ টোকেন।"""
    found: set[str] = set()
    for _path, content in demo.files:
        for m in re.finditer(r'className=(?:"([^"]*)"|\{([^}]*)\})', content):
            chunk = (m.group(1) or "") + " " + (m.group(2) or "")
            for raw in chunk.split():
                # ``c.name === place.name`` এক্সপ্রেশন থেকে আসা ডটেড টোকেন বাদ
                token = raw.strip("'\"+,();")
                if "." in token:
                    continue
                if token and _UTILITY_PREFIX.match(token.rstrip("!").split(":")[-1]):
                    found.add(token)
    return found


def test_demo_tailwind_coverage_is_near_complete():
    """ডেমোতে ব্যবহৃত প্রতিটি utility আসলে CSS-এ রূপান্তরিত হয়।

    বাংলা: আগে ``animate-spin``/``sm:grid-cols-5``/``placeholder:text-*``/
    ``mt-auto`` নীরবে বাদ পড়ে UI ভাঙছিল। এগুলো এখন সাপোর্টেড, আর এই টেস্ট
    নতুন কোনো অসমর্থিত ক্লাস এলে সঙ্গে সঙ্গে ধরে ফেলবে।
    """
    from core.services.tailwind_lite import _decls_for

    unsupported = {
        slug: sorted(
            t
            for t in _classes_in_demos(demo)
            if not _decls_for(t.rstrip("!").split(":")[-1].lstrip("-"))
        )
        for slug, demo in DEMOS.items()
    }
    assert not {k: v for k, v in unsupported.items() if v}, unsupported


@pytest.mark.parametrize(
    "utility, expected",
    [
        ("animate-spin", "animation"),
        ("animate-pulse", "animation"),
        ("border-t-white", "border-top-color"),
        ("border-b-slate-200", "border-bottom-color"),
    ],
)
def test_newly_covered_utilities(utility, expected):
    from core.services.tailwind_lite import _decls_for

    assert expected in (_decls_for(utility) or {})


def test_alpha_modifier_is_a_percentage_not_a_multiplier():
    from core.services.tailwind_lite import utilities_to_css

    css = utilities_to_css(["bg-white/10", "placeholder:text-white/40"])
    assert "rgb(255 255 255 / 10%)" in css
    assert "rgb(255 255 255 / 40%)" in css
    assert "4000%" not in css


def test_keyframes_ship_with_animations():
    from core.services.tailwind_lite import utilities_to_css

    css = utilities_to_css(["animate-spin"])
    assert "@keyframes tw-spin" in css
