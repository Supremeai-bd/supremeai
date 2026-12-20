"""core/tests/services/test_preview_assembly_injection.py — CodeQL `py/bad-tag-filter` (HIGH)।

বাংলা: CI-র CodeQL গেট PR #1994-এ ঠিক একটি HIGH (7.8) finding ধরেছিল:
`core/services/preview/assemble.py` — `py/bad-tag-filter`। কারণ: ব্যবহারকারীর
প্রিভিউ-HTML থেকে `<head>` সরানোর regex এক-লাইনের ও ঢিলা ছিল
(`</head>` না থাকলে কিছুই বাদ যেত না), ফলে ব্যবহারকারীর কনটেন্ট আমাদের নিজের
`<head>`-এ ঢুকে যেত — অর্থাৎ arbitrary `<script>`। একই শ্রেণির দ্বিতীয় ঝুঁকি:
CSS-এ `</style>` দিয়ে `<style>` ব্লক ভেঙে বেরিয়ে আসা।

টেস্ট দুটি স্তরে চলে: (১) প্রতিটি ইনজেকশন-পেলোড অস্বীকার করা হয় কি না;
(২) বৈধ প্রিভিউ ঠিকঠাক কাজ করে কি না (সুরक्षा যেন কার্যকারিতা না ভাঙে)।
"""

from __future__ import annotations

from core.services.preview.assemble import _assemble_from_html
from core.services.preview.limits import PreviewFile


def _html(path: str, content: str) -> dict[str, PreviewFile]:
    return {path: PreviewFile(path=path, content=content)}


def _assemble(files: dict[str, PreviewFile], css: str = "") -> str:
    return _assemble_from_html(files, "index.html", None, css, "", set(), "Preview")


# ── ১. head-এ script break-out ───────────────────────────────────────────────


def test_script_without_head_close_never_reaches_the_document_head():
    """`</head>` না থাকলেও ব্যবহারকারীর `<script>` আমাদের head-এ ঢুকতে পারবে না।"""
    out = _assemble(_html("index.html", '<div id="root">x</div><script>alert("XSS")</script>'))
    assert 'alert("XSS")' not in out
    head = out[: out.find("</head>")]
    assert "<script>alert" not in head


def test_head_close_with_trailing_space_cannot_smuggle_meta_into_the_body():
    """আসল CodeQL প্যাটার্ন: `</head >` (স্পেসসহ) পুরনো regex-এ ধরা পড়ত না,
    ফলে ব্যবহারকারীর `<meta http-equiv=refresh>` আমাদের ডকুমেন্টে ঢুকে
    open-redirect তৈরি করত। এখন সেটিও বাদ যায়।"""
    out = _assemble(
        _html(
            "index.html",
            '<head><meta http-equiv="refresh" content="0;url=https://evil.example">'
            '</head ><div id="root">hi</div>',
        )
    )
    assert "evil.example" not in out
    assert "hi" in out


def test_script_before_body_is_discarded_with_the_head_region():
    """`<head>`-অঞ্চলে (আমাদের নিজের ব্লকের আগে) লেখা স্ক্রিপ্টও বাদ যাবে।"""
    out = _assemble(
        _html(
            "index.html",
            '<html><head><script src="https://evil.example/x.js"></script></head>'
            '<body><div id="root">ok</div></body></html>',
        )
    )
    assert "evil.example" not in out


def test_body_script_is_stripped_even_when_wrapped():
    """`<body>` ভিতরের `<script>`ও বাদ যায় (প্রিভিউতে ইউজার-স্ক্রিপ্ট চলে না)।"""
    out = _assemble(
        _html(
            "index.html",
            '<html><body><script>alert(1)</script><div id="root">ok</div></body></html>',
        )
    )
    assert "alert(1)" not in out
    assert "ok" in out


# ── ২. CSS → `<style>` break-out ─────────────────────────────────────────────


def test_css_cannot_close_the_style_block():
    """CSS-এ `</style>` থাকলে ব্লক ভাঙা যাবে না — `<\\/style>` হয়ে নিরীহ থাকে।"""
    out = _assemble(
        _html("index.html", '<body><div id="root">x</div></body>'),
        css='body{color:red}</style><script>alert("CSS")</script>',
    )
    assert "</style><script" not in out
    assert r"<\/style>" in out  # ভাঙা, কিন্তু অকার্যকর


def test_imported_css_is_escaped_the_same_way():
    """আলাদা CSS ফাইল থেকে আসা ধ্বংসাত্মক CSS-ও একইভাবে নিরীহ হয়।"""
    files = {
        "index.html": PreviewFile(path="index.html", content='<body><div id="root">x</div></body>'),
        "evil.css": PreviewFile(path="evil.css", content="a{}</style><script>alert(1)</script>"),
    }
    out = _assemble_from_html(files, "index.html", None, "", "", set(), "Preview")
    assert "</style><script" not in out


# ── ৩. বৈধ প্রিভিউ অটুট ─────────────────────────────────────────────────────


def test_legit_head_metadata_and_body_survive():
    """সুরক্ষা কার্যকারিতা ভাঙবে না: title + body কনটেন্ট ঠিক থাকবে।"""
    out = _assemble(
        _html(
            "index.html",
            "<html><head><title>My App</title></head>"
            '<body><div id="root">hello</div></body></html>',
        )
    )
    assert "<title>My App</title>" in out
    assert "hello" in out
    assert out.lstrip().startswith("<!DOCTYPE html>")


def test_document_without_html_wrapper_still_renders():
    """খালি ফ্র্যাগমেন্টও (wrapper ছাড়া) আগের মতোই রেন্ডার হবে।"""
    out = _assemble(_html("index.html", '<div id="root">bare</div>'))
    assert "bare" in out
    assert out.count("<html") == 1
