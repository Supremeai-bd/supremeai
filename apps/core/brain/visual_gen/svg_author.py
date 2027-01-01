"""svg_author — model-লেখা SVG আঁকা (issue #3280): user-এর যেকোনো অনুরোধ → কোড → ছবি।

বাংলা মন্তব্য: rule director শুধু catalog-এর primitive-ই আঁকতে পারে; keyword না মিললে
default composition — অর্থাৎ যে অনুরোধ "বোঝা যায়নি" তার জন্য একই ordinary ছবি।
Owner-এর পরিকল্লনা হলো system নিজে বুঝে আঁকার কোড লিখবে। এই মডিউল সেই লেন:
মডেল (Tiny Brain / pool-এর যেকোনো chat মডেল) অনুরোধ থেকে standalone ``<svg>`` লেখে,
আর এখানকার **কঠোর allowlist sanitizer** সেটি নিরাপদ করে আমাদের নিজের root-এ
re-serialize করে। কোনো ব্যর্থতায় কখনো আংশিক/অনিরাপদ আউটপুট নয় — ``None``।

শুধু stdlib (bridge doctrine) — মডেল-কল ``llm_call: Callable[[str], str]`` ইনজেক্ট করা হয়,
তাই টেস্টে fake callable, gateway-তে ModelRouter।
"""

from __future__ import annotations

import html
import os
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable

SVG_NS = "http://www.w3.org/2000/svg"
MODEL_NAME = "code-to-image (llm-svg-author)"

#: সীমা — মডেল over-_output বা abuse-এ image payload/element বাঁধতে।
MAX_BYTES = 200_000
MAX_ELEMENTS = 5_000
MAX_DEPTH = 32
MAX_COORD = 100_000.0

#: অনুমোদিত SVG উপাদান — শুধু আঁকার উপাদান; script/foreignObject/image/a/style নেই।
ALLOWED_TAGS: frozenset[str] = frozenset(
    {
        "svg", "g", "defs", "symbol", "use", "title", "desc",
        "rect", "circle", "ellipse", "line", "polyline", "polygon", "path",
        "text", "tspan",
        "linearGradient", "radialGradient", "stop", "pattern", "clipPath", "mask",
        "filter", "feGaussianBlur", "feOffset", "feBlend", "feDropShadow",
        "feColorMatrix", "feFlood", "feComposite", "feMerge", "feMergeNode",
    }
)

#: অনুমোদিত attribute-নাম (সব ট্যাগে একই তালিকা; নিচে value-নিয়ম আলাদা)।
ALLOWED_ATTRS: frozenset[str] = frozenset(
    {
        # জ্যামিতি
        "x", "y", "x1", "y1", "x2", "y2", "width", "height", "cx", "cy", "r",
        "rx", "ry", "fx", "fy", "d", "points", "transform", "dx", "dy",
        # রং / আঁকা
        "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width",
        "stroke-opacity", "stroke-linecap", "stroke-linejoin",
        "stroke-dasharray", "stroke-dashoffset", "stroke-miterlimit",
        "opacity", "clip-path", "clip-rule", "mask", "filter", "paint-order",
        "vector-effect", "color-interpolation-filters",
        # gradient / pattern
        "offset", "stop-color", "stop-opacity", "gradientUnits",
        "gradientTransform", "spreadMethod", "patternUnits",
        "patternContentUnits", "patternTransform",
        # filter primitives
        "in", "in2", "result", "stdDeviation", "mode", "values", "type",
        "tableValues", "slope", "intercept", "operator", "k1", "k2", "k3", "k4",
        "flood-color", "flood-opacity", "preserveAspectRatio",
        # টেক্সট
        "font-size", "font-family", "font-weight", "font-style",
        "text-anchor", "dominant-baseline", "letter-spacing", "rotate",
        "textLength", "lengthAdjust",
        # রেফারেন্স (url(#id) / use href="#id") — same-document identifier
        "id", "class",
    }
)
_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_\-.:]*$")
_CLASS_RE = re.compile(r"^[A-Za-z0-9_\- ]*$")

#: এই attribute-গুলোর value শুধু সংখ্যা/সেপারেটর/প্যাথ-কমান্ড হতে পারে।
_NUMERIC_VALUE_ATTRS: frozenset[str] = frozenset(
    {
        "x", "y", "x1", "y1", "x2", "y2", "width", "height", "cx", "cy", "r",
        "rx", "ry", "fx", "fy", "d", "points", "transform", "dx", "dy", "rotate",
        "stroke-width", "stroke-dashoffset", "stroke-miterlimit", "offset",
        "gradientTransform", "patternTransform", "stdDeviation", "values",
        "tableValues", "slope", "intercept", "k1", "k2", "k3", "k4",
        "letter-spacing", "textLength", "stroke-dasharray",
    }
)
_NUMERIC_VALUE_RE = re.compile(r"^[A-Za-z0-9eE.,\-+()\s%*]+$")
#: কঠোর গ্রামার — এগুলোতে ইচ্ছামতো অক্ষর নয় (expression()/url() ঢোকানো আটকাতে)।
_TRANSFORM_FUNC = r"(?:matrix|translate|scale|rotate|skewX|skewY)\(\s*[-+0-9eE.,\s]*\)"
_TRANSFORM_VALUE_RE = re.compile(rf"^{_TRANSFORM_FUNC}(?:[\s,]+{_TRANSFORM_FUNC})*$")
_PATH_VALUE_RE = re.compile(r"^[MmLlHhVvCcSsQqTtAaZz][-+0-9eE.,\sMmLlHhVvCcSsQqTtAaZz]*$")
_POINTS_VALUE_RE = re.compile(r"^[-+0-9eE.,\s]+$")
_TRANSFORM_ATTRS: frozenset[str] = frozenset({"transform", "gradientTransform", "patternTransform"})
_LOCAL_URL_RE = re.compile(r"url\(\s*['\"]?#[^)\s'\"]+['\"]?\s*\)")
_BAD_URL_RE = re.compile(r"url\s*\(", re.IGNORECASE)
_FONT_FAMILY_RE = re.compile(r"^[A-Za-z0-9 ,.'\"\-]+$")
_COLOR_ATTRS: frozenset[str] = frozenset(
    {"fill", "stroke", "stop-color", "flood-color", "color", "lighting-color"}
)
_COLOR_RE = re.compile(
    r"^(#[0-9A-Fa-f]{3,8}|[A-Za-z]+|rgba?\([^)]*\)|hsla?\([^)]*\)|transparent|none|currentColor)$"
)

_SVG_AUTHOR_SYSTEM = """\
You are SupremeAI's SVG illustrator. Draw the user's request as ONE standalone \
SVG illustration — you write the drawing code yourself.
Rules:
- Output ONLY the <svg>...</svg> markup. No markdown fences, no explanation, \
no HTML, no text before or after.
- Use viewBox="0 0 {width} {height}". Flat vector illustration style with \
layered shapes; gradients, groups, defs and clipPath are welcome.
- Depict the user's ACTUAL subject, setting, colours, time of day and mood. \
The request may be in any language (Bengali, Banglish, English) — understand \
its meaning and draw that.
- COMPOSITION: fill the whole canvas as a complete scene in painter's order — \
a background covering the entire viewBox (sky, wall or ground, usually a \
gradient), a midground (horizon, furniture, landscape), then the main subject. \
The main subject must be LARGE (roughly 45-65% of the canvas) and clearly \
recognisable. Never leave most of the canvas empty and never draw a tiny \
subject floating in the middle.
- BUILD SUBJECTS FROM PARTS: assemble each subject from several shapes (ellipses, \
rounded rects, smooth paths) and add the details that make it recognisable \
(e.g. a cat: body, head, two triangular ears, eyes, whiskers, tail; a bicycle: \
two big wheel circles with spokes, a frame, handlebar and seat). Use 2-3 \
shades of every colour for light and shadow, plus a soft ground shadow under \
objects.
- Allowed: shapes, paths, gradients, groups, clipPath, text. NEVER use \
<script>, <foreignObject>, <image>, <a>, external links, event handlers \
(on...=), CSS <style>, or url(...) pointing outside the document \
(url(#id) inside the document is fine).
- BUDGET: aim for 60-200 elements and under 8 KB of markup. Never repeat the \
same shape over and over. Close every tag and always finish with </svg>. \
Do not add captions or labels unless the user asks for text.
"""


def svg_authoring_mode() -> str:
    """``SUPREMEAI_SVG_AUTHOR`` → ``fallback`` (default) | ``always`` | ``off``।"""
    mode = os.getenv("SUPREMEAI_SVG_AUTHOR", "fallback").strip().lower()
    return mode if mode in {"fallback", "always", "off"} else "fallback"


def build_svg_author_prompt(requirement: str, width: int, height: int) -> str:
    safe = html.escape((requirement or "").strip())[:1000]
    return (
        _SVG_AUTHOR_SYSTEM.format(width=width, height=height)
        + f"\n\nUser request: {safe}\nCanvas: {width}x{height}\n"
    )


def extract_svg(raw: str) -> str | None:
    """model-আউটপুট থেকে ``<svg …>…</svg>`` বের করা (code fence থাকলেও)।"""
    text = (raw or "").strip()
    start = text.find("<svg")
    if start < 0:
        return None
    end = text.rfind("</svg>")
    if end < start:
        return None
    return text[start : end + len("</svg>")]


#: ০..১ এর মধ্যে থাকা বাধ্যতামূলক opacity-ধরনের attribute।
_UNIT_FLOAT_ATTRS: frozenset[str] = frozenset(
    {"opacity", "fill-opacity", "stroke-opacity", "stop-opacity", "flood-opacity"}
)


def _bad_value(name: str, value: str) -> bool:
    stripped = value.strip()
    # same-document reference: url(#id) — gradient/pattern/filter/clip-path-এর জন্য একমাত্র অনুমোদিত url()।
    if _LOCAL_URL_RE.fullmatch(stripped):
        return False
    if _BAD_URL_RE.search(value):  # বাইরের কোনো url(...) — নিষিদ্ধ (exfiltration/external fetch)।
        return True
    if name in _UNIT_FLOAT_ATTRS:
        try:
            return not 0.0 <= float(stripped) <= 1.0
        except ValueError:
            return True
    if name in _TRANSFORM_ATTRS and not _TRANSFORM_VALUE_RE.fullmatch(stripped):
        return True
    if name == "d" and not _PATH_VALUE_RE.fullmatch(stripped):
        return True
    if name == "points" and not _POINTS_VALUE_RE.fullmatch(stripped):
        return True
    if name in _NUMERIC_VALUE_ATTRS and not _NUMERIC_VALUE_RE.match(value):
        return True
    if name in _COLOR_ATTRS and not _COLOR_RE.match(stripped):
        return True
    if name == "font-family" and not _FONT_FAMILY_RE.match(value):
        return True
    if name == "id" and not _ID_RE.match(stripped):
        return True
    if name == "class" and not _CLASS_RE.match(stripped):
        return True
    if name in _NUMERIC_VALUE_ATTRS:
        # সংখ্যা-সীমা: বিশাল মান renderer-এ সমস্যা করে।
        for number in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", value):
            try:
                if abs(float(number)) > MAX_COORD:
                    return True
            except ValueError:
                return True
    return False


def _local_name(tag: str) -> tuple[str | None, str]:
    if tag.startswith("{"):
        ns, _, local = tag[1:].partition("}")
        return ns, local
    return None, tag


def sanitize_authored_svg(
    raw: str, width: int, height: int, *, aria_label: str = "SupremeAI visual"
) -> str | None:
    """মডেল-লেখা SVG → নিরাপদ standalone SVG, নইলে ``None``।

    নিয়ম: DOCTYPE/ENTITY নিষিদ্ধ; XML-parse বাধ্যতামূলক; শুধু allowlist-ভুক্ত ট্যাগ
    (SVG namespace-এ) ও attribute; ``on*``/``style``/external-``href`` নিষিদ্ধ;
    ``url(#…)`` ছাড়া কোনো ``url()`` নিষিদ্ধ; element/depth/byte সীমা।
    আউটপুট সবসময় আমাদের নিজের root (viewBox + size) থেকে re-serialize করা।
    """
    text = (raw or "").strip()
    if not text or "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        return None
    if len(text.encode("utf-8")) > MAX_BYTES:
        return None
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    ns, local = _local_name(root.tag)
    if local != "svg" or (ns not in {None, SVG_NS}):
        return None
    # মডেলের viewBox রাখা হয় (তার নিজের কোঅর্ডিনেট-সিস্টেম), আমাদের canvas-এ scale।
    view_box = root.get("viewBox")
    if view_box:
        parts = view_box.replace(",", " ").split()
        try:
            if len(parts) != 4 or float(parts[2]) <= 0 or float(parts[3]) <= 0:
                return None
            if max(float(parts[2]), float(parts[3])) > 8192 or min(map(float, parts[:2])) < -MAX_COORD:
                return None
        except ValueError:
            return None
    else:
        view_box = f"0 0 {width} {height}"

    clean = ET.Element(f"{{{SVG_NS}}}svg", {
        "viewBox": view_box,
        "width": str(width),
        "height": str(height),
        "preserveAspectRatio": "xMidYMid meet",
        "role": "img",
        "aria-label": aria_label[:80],
    })
    count = 0
    stack: list[tuple[ET.Element, ET.Element, int]] = [(child, clean, 1) for child in reversed(list(root))]
    while stack:
        node, parent, depth = stack.pop()
        count += 1
        if count > MAX_ELEMENTS or depth > MAX_DEPTH:
            return None
        node_ns, node_local = _local_name(node.tag)
        if node_ns not in {None, SVG_NS} or node_local not in ALLOWED_TAGS:
            return None
        if node_local in {"title", "desc"}:
            # মডেলের <title>/<desc> রাখা হয় না — আমাদের aria-label-ই অ্যাক্সেসিবল নাম।
            continue
        attrs: dict[str, str] = {}
        for key, value in node.attrib.items():
            _, attr_name = _local_name(key)
            lowered = attr_name.lower()
            if lowered.startswith("on") or attr_name in {"style", "href", "srcdoc", "base"}:
                if attr_name == "href" and node_local == "use" and value.startswith("#"):
                    attrs["href"] = value  # same-document reference only
                    continue
                return None
            if attr_name not in ALLOWED_ATTRS:
                return None
            if _bad_value(attr_name, value):
                return None
            attrs[attr_name] = value
        new_node = ET.SubElement(parent, f"{{{SVG_NS}}}{node_local}", attrs)
        if node_local in {"text", "tspan"}:
            new_node.text = (node.text or "")[:500]
        for child in reversed(list(node)):
            stack.append((child, new_node, depth + 1))
    if len(list(clean)) == 0:
        return None
    ET.register_namespace("", SVG_NS)  # `<svg xmlns=…>` — `ns0:` prefix নয়
    out = ET.tostring(clean, encoding="unicode")
    return out if len(out.encode("utf-8")) <= MAX_BYTES else None


def compose_svg_with_llm(
    requirement: str,
    llm_call: Callable[[str], str],
    width: int,
    height: int,
) -> dict | None:
    """requirement → model-লেখা sanitized SVG। যেকোনো ব্যর্থতায় ``None`` (caller fallback নেবে)।"""
    if not (requirement or "").strip():
        return None
    try:
        raw = llm_call(build_svg_author_prompt(requirement, width, height))
    except Exception:
        return None
    svg = sanitize_authored_svg(
        extract_svg(raw) or "", width, height, aria_label=(requirement or "SupremeAI visual")[:80]
    )
    if svg is None:
        return None
    return {"svg": svg, "model": MODEL_NAME}


def default_llm_call() -> Callable[[str], str] | None:
    """Gateway/core route-এর জন্য model-কল: core-এর ModelRouter (env key = Infisical-hydrated)।

    বাংলা: lazy import — router না থাকলে/না চললে ``None`` (caller rule fallback-এ থাকবে)।
    """
    try:
        from core.brain.model_router import ModelRouter
    except Exception:
        return None

    def _call(prompt: str) -> str:
        result = ModelRouter().route_and_generate(prompt, task_type="general", max_cost=0.01)
        if not isinstance(result, dict) or not result.get("success"):
            raise RuntimeError(result.get("error") if isinstance(result, dict) else "router failure")
        return str(result.get("text") or "")

    return _call
