"""Tailwind-subset কভারেজ: ডেমোতে ব্যবহৃত প্রতিটি utility সত্যিই CSS হয়।

বাংলা: নীরব বাদ-পড়া (``animate-spin``, ``mt-auto``, ``sm:grid-cols-5``) আগে UI
ভেঙেছিল; এই টেস্ট নতুন অসমর্থিত ক্লাস সঙ্গে সঙ্গে ধরে ফেলে।
"""

from __future__ import annotations

import re

import pytest

from core.services.demos import DEMOS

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


def test_every_demo_module_exports_what_it_imports():
    """ক্রস-ফাইল ইমপোর্টের প্রতিটি নাম সত্যিই export হয়েছে কি না।

    বাংলা: refactor-এ ``DAYS``/``WEATHER_CODES`` export হারিয়ে গিয়েছিল →
    ব্রাউজারে ``undefined``, প্রিভিউ ফাঁকা (বিল্ড কিন্তু "সফল")। এই টেস্ট
    সেই শ্রেণির নীরব ভাঙা ধরে।
    """
    from core.services.preview.linking import _link_module, _transform_module

    for slug, demo in DEMOS.items():
        modules = {
            p: _link_module(_transform_module(c, p))
            for p, c in demo.files
            if p.endswith((".ts", ".tsx"))
        }
        for path, code in modules.items():
            for m in re.finditer(r"import\s*\{([^}]*)\}\s*from\s*'\./([^']+)'", code):
                names = [n.strip() for n in m.group(1).split(",") if n.strip()]
                target = "src/" + m.group(2).lstrip("./").replace(".ts", "").replace(".tsx", "")
                src = next((c for p, c in modules.items() if p.startswith(target)), None)
                assert src is not None, f"{slug}: {path} imports missing module {target}"
                for name in names:
                    assert re.search(rf"exports\[{json.dumps(name)}\]", src), (
                        f"{slug}: {path} imports {name} but {target} never exports it"
                    )
