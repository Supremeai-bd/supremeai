"""
browser/set_of_marks.py — AXTree/interactive-element numbering for the Live
Remote Browser (#1998, plan item 2).

Instead of shipping raw HTML to the model, interactive elements get a NUMBER
BOX drawn over the #1997 canvas frame; the model (or the caller) answers with
a number, and the mark's bbox is the click coordinate — deterministic, no
VLM round-trip. ``vision_grounding`` stays as the fallback for targets no
mark matches (the spec's "semantic_dom + vision_grounding মিলিয়ে ক্লিক").

Pure-data module: ``build_marks``/``overlay_payload``/``find_mark`` are
plain functions (unit-tested without a browser); ``extract_interactive_
elements`` is the only page-facing piece and is exercised against a recorder
double.
"""

from __future__ import annotations

import json
from typing import Any
import logging

logger = logging.getLogger(__name__)

__all__ = [
    "MARK_CAP",
    "build_marks",
    "overlay_payload",
    "find_mark",
    "extract_interactive_elements",
    "INTERACTIVE_JS",
]

#: Canvas overlay budget — beyond this the numbered boxes hurt more than help.
MARK_CAP = 50

#: Runs in the page: collect visible interactive elements with viewport-relative
#: bounding boxes (the numbers are drawn client-side from this payload).
INTERACTIVE_JS = """
() => {
  const sel = 'a[href],button,input,select,textarea,[role=button],[role=link],[role=tab],[onclick],[tabindex]:not([tabindex="-1"])';
  const out = [];
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    if (r.bottom < 0 || r.right < 0) continue;  // off-screen top/left
    if (r.top > innerHeight || r.left > innerWidth) continue;
    const style = getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none') continue;
    const isTextEntry = el.tagName === 'INPUT' || el.tagName === 'TEXTAREA';
    const name = (el.getAttribute('aria-label') || el.getAttribute('placeholder') ||
      (isTextEntry ? '' : el.innerText) || el.getAttribute('title') || '').trim();
    out.push({
      role: (el.getAttribute('role') || el.tagName.toLowerCase()),
      name: name.slice(0, 120),
      bbox: {x: r.x, y: r.y, width: r.width, height: r.height},
      interactive: true
    });
    if (out.length >= 100) break;
  }
  return out;
}
"""


def _bbox_of(element: dict[str, Any]) -> tuple[float, float, float, float] | None:
    """Normalize bbox shapes ([x,y,w,h] or {x,y,width,height}) → (x,y,w,h)."""
    raw = element.get("bbox")
    try:
        if isinstance(raw, dict):
            x, y = float(raw["x"]), float(raw["y"])
            w, h = float(raw["width"]), float(raw["height"])
        elif isinstance(raw, (list, tuple)) and len(raw) == 4:
            x, y, w, h = (float(v) for v in raw)
        else:
            return None
    except (KeyError, TypeError, ValueError) as exc:
        logger.debug("set_of_marks: bbox read failed")
        return None
    if w <= 0 or h <= 0:
        return None
    return x, y, w, h


def build_marks(elements: list[dict[str, Any]], *, cap: int = MARK_CAP) -> list[dict[str, Any]]:
    """Number the interactive elements (spec: ইন্টার‌্যাকটিভ এলিমেন্টে নম্বর-বক্স).

    Filters to interactive entries with a usable bbox, drops duplicate boxes
    (same rounded geometry — e.g. nested anchors), and numbers sequentially
    from 1 in input order (stable numbering across refreshes of the same DOM).
    """
    marks: list[dict[str, Any]] = []
    seen: set[tuple[int, int, int, int]] = set()
    for element in elements:
        if not element.get("interactive", True):
            continue
        box = _bbox_of(element)
        if box is None:
            continue
        x, y, w, h = box
        key = (round(x), round(y), round(w), round(h))
        if key in seen:
            continue
        seen.add(key)
        name = str(element.get("name") or "").strip()
        role = str(element.get("role") or "").strip()
        marks.append(
            {
                "n": len(marks) + 1,
                "label": (name or role)[:60],
                "role": role,
                "x": round(x, 1),
                "y": round(y, 1),
                "width": round(w, 1),
                "height": round(h, 1),
            }
        )
        if len(marks) >= cap:
            break
    return marks


def overlay_payload(
    marks: list[dict[str, Any]], *, frame_width: int = 1280, frame_height: int = 720
) -> dict[str, Any]:
    """Canvas-overlay contract: frame space + numbered boxes in one payload."""
    return {
        "type": "marks",
        "frame": {"width": frame_width, "height": frame_height, "format": "jpeg"},
        "count": len(marks),
        "marks": marks,
    }


def find_mark(marks: list[dict[str, Any]], target: str) -> dict[str, Any] | None:
    """Deterministic mark lookup for a textual target (case-insensitive).

    Exact label match wins; otherwise a substring/word match on the label.
    None means "no mark" — the caller falls back to vision_grounding (never
    guesses coordinates itself).
    """
    needle = str(target or "").strip().casefold()
    if not needle:
        return None
    for mark in marks:
        if str(mark.get("label", "")).casefold() == needle:
            return mark
    for mark in marks:
        if needle in str(mark.get("label", "")).casefold():
            return mark
    return None


async def extract_interactive_elements(page: Any) -> list[dict[str, Any]]:
    """Run INTERACTIVE_JS on the page and normalize the result.

    Any failure returns [] (honest empty — an overlay of nothing is better
    than an exception mid-session; the caller still has vision fallback).
    """
    try:
        raw = await page.evaluate(INTERACTIVE_JS)
    except Exception as exc:  # noqa: BLE001 — page may be gone/navigating
        logger.debug("set_of_marks: interactive extraction failed, page may be gone")
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            logger.debug("set_of_marks: element parse failed")
            return []
    if not isinstance(raw, list):
        return []
    return [e for e in raw if isinstance(e, dict)]
