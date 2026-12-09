"""JSX precompiler — build-time ``React.createElement`` (Babel লাগে না)।

বাংলা মন্তব্য
==============
এই ট্রান্সফর্মারটি ছোট ও সতর্ক: যা বুঝি না তা *বদলাই না* (fail-soft), আর
সেগুলোর জন্য ব্রাউজার-Babel ব্যাকআপ থাকে। তাই এখানে দুটো জিনিস লক করা হয় —
(১) সাধারণ JSX ঠিকঠাক রূপান্তর, (২) অবোধ্য ইনপুটে সোর্স অপরিবর্তিত।
"""

from __future__ import annotations

import pytest

from core.services.jsx_elements import _parse_jsx
from core.services.jsx_precompiler import JSXTransformError, precompile_jsx


def test_element_with_attributes_and_children():
    out = precompile_jsx('const a = <div className="card" id={x}>Hi {name}!</div>;')
    assert out == (
        'const a = React.createElement(\'div\', {className: "card", id: (x)}, '
        '"Hi", (name), "!");'
    )


def test_self_closing_component_and_fragment():
    assert precompile_jsx("return <App />;") == "return React.createElement(App, null);"
    out = precompile_jsx("const el = <><b>a</b><i>b</i></>;")
    assert out.startswith("const el = React.createElement(React.Fragment, null, ")
    assert out.count("React.createElement('b'") == 1


def test_nested_jsx_inside_braces_is_converted():
    out = precompile_jsx("const el = <ul>{items.map((i) => <li key={i}>{i}</li>)}</ul>;")
    assert "React.createElement('ul'" in out
    assert "React.createElement('li', {key: (i)}, (i))" in out
    assert "<li" not in out


def test_conditional_and_logical_children():
    out = precompile_jsx("return <p>{ok ? <b>y</b> : 'n'}{bad && <i>z</i>}</p>;")
    assert "React.createElement('b'" in out and "React.createElement('i'" in out
    assert "<b" not in out and "<i" not in out


def test_spread_props_and_expression_attribute():
    out = precompile_jsx("const c = <Comp {...props} data-x={a + b} title='hi' />;")
    assert out == 'const c = React.createElement(Comp, {...props, "data-x": (a + b), title: "hi"});'
    # data-/aria- অ্যাট্রিবিউট object-key হিসেবে অবৈধ → quoted হতেই হবে
    assert precompile_jsx('<div aria-label="x" />') == 'React.createElement(\'div\', {"aria-label": "x"})'



def test_comparisons_and_templates_are_not_touched():
    src = "if (a < b && c <= d) { t = `x ${a < b}`; }\nconst y = <b>z</b>;"
    out = precompile_jsx(src)
    assert "a < b && c <= d" in out and "`x ${a < b}`" in out
    assert "React.createElement('b', null, \"z\")" in out


def test_comments_and_strings_containing_tags_survive():
    src = '// <div>not jsx</div>\nconst s = "<span>x</span>";\nconst el = <i />;'
    out = precompile_jsx(src)
    assert "// <div>not jsx</div>" in out
    assert '"<span>x</span>"' in out
    assert out.endswith("const el = React.createElement('i', null);")


def test_jsx_text_whitespace_is_collapsed_like_react():
    out = precompile_jsx("<p>\n  hello\n  world\n</p>")
    assert '"hello world"' in out


def test_broken_jsx_is_left_untouched():
    """ভাঙা JSX → fail-soft: সোর্স অপরিবর্তিত (ব্রাউজার-Babel ব্যাকআপই ধরবে)।"""
    broken = "const a = (<div"
    assert precompile_jsx(broken) == broken


def test_broken_nested_markup_never_raises_at_build_time():
    """আংশিক রূপান্তর হলেও বিল্ড ভাঙে না — এরর ব্রাউজারে স্পষ্ট বার্তা হয়ে ওঠে।"""
    assert isinstance(precompile_jsx("const a = (<><b>x</b>"), str)


@pytest.mark.parametrize("broken", ["<div", "<>", '<div className={"x">'])
def test_parser_signals_the_error_internally(broken):
    """অভ্যন্তরীণ পার্সার স্পষ্ট ব্যর্থ হয় — কল-সাইট শুধু সেটি গিলে ফেলে।"""
    with pytest.raises(JSXTransformError):
        _parse_jsx(broken, 0)


def test_ambiguous_less_than_is_left_alone():
    """``a <div`` কম্পারিজনও হতে পারে → fail-soft: সোর্স অপরিবর্তিত।"""
    assert precompile_jsx("const x = y <div;") == "const x = y <div;"


# ── regression: TS stripper (refactor-এ ধরা পড়া দুটো বাস্তব বাগ) ───────────
def test_multiblock_type_aliases_leave_no_orphan_body():
    """``export type A = {…};`` / ``export type B = {…};`` — হেডার ও বডি দুটোই যায়।

    বাংলা: আগে লাইন-ম্যাচিং regex-এর ``\\s*`` newline পেরিয়ে শুধু হেডার-লাইন
    মুছত, টাইপ-বডি orphan হয়ে সিনট্যাক্স-এরর হতো (multi-module demo-তে ধরা পড়ে)।
    """
    from core.services.preview.typescript import _strip_ts_types

    src = (
        "export type Place = { id: number; name: string };\n"
        "export const QUICK = [{ id: 1 }];\n"
        "export type Current = {\n"
        "  a: number;\n"
        "  b: number;\n"
        "};\n"
        "export function f(): number { return 1; }\n"
    )
    out = _strip_ts_types(src)
    assert "number;" not in out and "id?" not in out
    assert "QUICK = [{ id: 1 }]" in out
    assert "function f()" in out
    # কোনো orphan টাইপ-বডি নেই → ব্রেস-ভারসাম্য ঠিক
    assert out.count("{") == out.count("}")
