"""#1998 Set-of-Marks — numbered canvas overlays (plan item 2).

Pure-data tests + a recorder double for the one page-facing function; no
browser, no core, no network.
"""

from __future__ import annotations

import set_of_marks as som


def _el(name, x, y, w=40, h=20, role="button", interactive=True, bbox_style="dict"):
    if bbox_style == "dict":
        bbox = {"x": x, "y": y, "width": w, "height": h}
    else:
        bbox = [x, y, w, h]
    return {"name": name, "role": role, "bbox": bbox, "interactive": interactive}


def test_build_marks_numbers_sequentially_from_one():
    marks = som.build_marks([_el("Login", 10, 10), _el("Search", 100, 50)])
    assert [m["n"] for m in marks] == [1, 2]
    assert marks[0]["label"] == "Login"
    assert marks[1]["x"] == 100.0


def test_build_marks_filters_non_interactive_and_bad_bboxes():
    marks = som.build_marks(
        [
            _el("keep", 0, 0),
            _el("skip", 5, 5, interactive=False),
            _el("zero-size", 9, 9, w=0),
            {"name": "no-bbox", "role": "x", "interactive": True},
            {"name": "junk-bbox", "role": "x", "bbox": "oops", "interactive": True},
        ]
    )
    assert [m["label"] for m in marks] == ["keep"]


def test_build_marks_accepts_list_bbox_and_dedups_geometry():
    marks = som.build_marks(
        [
            _el("a", 10, 10, bbox_style="list"),
            _el("a-dup", 10.2, 10.1, bbox_style="list"),  # same rounded box
            _el("b", 200, 200),
        ]
    )
    assert [m["label"] for m in marks] == ["a", "b"]
    assert [m["n"] for m in marks] == [1, 2]


def test_build_marks_respects_cap():
    elements = [_el(f"m{i}", i * 10, 0) for i in range(60)]
    marks = som.build_marks(elements, cap=50)
    assert len(marks) == 50
    assert marks[-1]["n"] == 50


def test_interactive_script_never_reads_current_form_values():
    assert ".value" not in som.INTERACTIVE_JS
    assert "placeholder" in som.INTERACTIVE_JS


def test_overlay_payload_contract():
    marks = som.build_marks([_el("Go", 1, 2)])
    payload = som.overlay_payload(marks)
    assert payload["type"] == "marks"
    assert payload["frame"] == {"width": 1280, "height": 720, "format": "jpeg"}
    assert payload["count"] == 1
    assert payload["marks"][0]["n"] == 1


def test_find_mark_exact_then_substring_then_none():
    marks = som.build_marks([_el("Sign in", 0, 0), _el("Advanced settings", 50, 50)])
    assert som.find_mark(marks, "Sign in")["n"] == 1
    assert som.find_mark(marks, "sign IN")["n"] == 1  # case-insensitive exact
    assert som.find_mark(marks, "settings")["n"] == 2  # substring fallback
    assert som.find_mark(marks, "definitely-absent") is None
    assert som.find_mark(marks, "") is None


class _RecorderPage:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.captured_js = None

    async def evaluate(self, js):
        self.captured_js = js
        if self.error:
            raise self.error
        return self.result


async def test_extract_runs_the_documented_js_and_parses():
    fixture = [
        {"name": "OK", "role": "button", "bbox": {"x": 1, "y": 2, "width": 3, "height": 4}, "interactive": True}
    ]
    page = _RecorderPage(result=fixture)
    elements = await som.extract_interactive_elements(page)
    assert elements == fixture
    # the injected JS must be the module contract (viewport boxes + interactive selector)
    assert "getBoundingClientRect" in page.captured_js
    assert 'a[href],button,input' in page.captured_js


async def test_extract_is_honest_on_failure_and_shapes():
    assert await som.extract_interactive_elements(_RecorderPage(error=RuntimeError("gone"))) == []
    assert await som.extract_interactive_elements(_RecorderPage(result="not-json")) == []
    assert await som.extract_interactive_elements(_RecorderPage(result='[{"name":"x"}]')) == [{"name": "x"}]
    assert await som.extract_interactive_elements(_RecorderPage(result={"not": "a list"})) == []
