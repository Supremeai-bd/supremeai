"""Renderer — SceneRecipe → SVG / standalone HTML / PNG (issue #7 ধাপ ৩)।

তিনটা backend, ক্রমানুসারে:

1. **SVG / HTML** — সবসময় কাজ করে (শুধু stdlib)। HTML টা live browser-এ
   খোলা যায়, কোনো external asset নেই।
2. **PNG via Playwright** — headless browser screenshot (issue-এর primary
   পথ)। dependency না থাকলে পরের backend-এ যায়।
3. **PNG via cairosvg** — হালকা fallback।

কোনো raster backend না থাকলে ``RasterBackendUnavailable`` — সেটা সৎ error,
না করে দেওয়া ছালা ছবি নয়। ``png_has_visible_pixels`` আলাদা থাকে যাতে
প্রতিটা backend-এর output একই assertion দিয়ে যাচাই হয়।

শুধু stdlib — কোনো বাইরের dependency নেই (bridge doctrine)।
"""

from __future__ import annotations

import html as _html
import struct
import zlib
from typing import Any

from .primitives import render_primitive
from .scene_recipe import SceneRecipe

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class RasterBackendUnavailable(RuntimeError):
    """কোনো raster backend (playwright/cairosvg) import করা যায়নি।"""


def render_svg(recipe: SceneRecipe) -> str:
    """Recipe → একটা স্বয়ংসম্পূর্ণ SVG (layers painter's order-এ)।"""
    w, h = recipe.canvas.width, recipe.canvas.height
    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
        f'width="{w}" height="{h}" role="img" '
        f'aria-label="{_html.escape(recipe.title or "SupremeAI visual")}">'
    ]
    parts.append(
        f'<rect width="{w}" height="{h}" fill="{recipe.canvas.background}"/>'
    )
    for index, layer in enumerate(recipe.layers):
        uid = f"l{index}s{recipe.seed}_"
        fragment = render_primitive(
            layer.primitive,
            w,
            h,
            recipe.palette,
            recipe.seed + index * 101,
            layer.params,
            uid,
        )
        opacity = "" if layer.opacity >= 1.0 else f' opacity="{layer.opacity}"'
        parts.append(f"<g{opacity}>{fragment}</g>")
    parts.append("</svg>")
    return "".join(parts)


def render_html(recipe: SceneRecipe) -> str:
    """Recipe → standalone HTML page (live preview; কোনো network request নেই)।"""
    svg = render_svg(recipe)
    title = _html.escape(recipe.title or "SupremeAI visual")
    meta = " · ".join(
        [
            f"{recipe.canvas.width}×{recipe.canvas.height}",
            f"{len(recipe.layers)} layer(s)",
            f"seed {recipe.seed}",
            "zero-cost code-to-image (issue #7)",
        ]
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{title} · SupremeAI</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{
    margin: 0; min-height: 100vh; display: grid; place-items: center;
    background: #070B0A; font-family: Inter, "Segoe UI", system-ui, sans-serif;
    padding: 32px 16px;
  }}
  main {{ max-width: 1100px; width: 100%; }}
  svg {{
    width: 100%; height: auto; display: block; border-radius: 16px;
    box-shadow: 0 24px 70px rgba(0,0,0,.55), 0 0 0 1px rgba(255,255,255,.08);
  }}
  footer {{
    display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap;
    color: #6E857B; font-size: 12.5px; margin-top: 14px; letter-spacing: .03em;
  }}
  footer strong {{ color: #34D399; font-weight: 600; }}
</style>
</head>
<body>
<main>
{svg}
<footer>
  <span><strong>SupremeAI</strong> · Tiny AI Brain → JSON recipe → code</span>
  <span>{meta}</span>
</footer>
</main>
</body>
</html>
"""


def _playwright_png(html_doc: str, width: int, height: int, scale: float) -> bytes:
    from playwright.sync_api import sync_playwright  # noqa: PLC0415 - optional backend

    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox"])
        try:
            page = browser.new_page(
                viewport={"width": width, "height": height},
                device_scale_factor=scale,
            )
            page.set_content(html_doc, wait_until="load")
            return page.screenshot(type="png", clip={"x": 0, "y": 0,
                                                     "width": width, "height": height})
        finally:
            browser.close()


def _cairosvg_png(svg_doc: str, width: int, height: int, scale: float) -> bytes:
    import cairosvg  # noqa: PLC0415 - optional backend

    return cairosvg.svg2png(
        bytestring=svg_doc.encode("utf-8"),
        output_width=int(width * scale),
        output_height=int(height * scale),
    )


def render_png(
    recipe: SceneRecipe,
    backend: str = "auto",
    scale: float = 1.0,
) -> bytes:
    """Recipe → PNG bytes। ``backend``: auto | playwright | cairosvg।

    ``auto`` ক্রম: playwright → cairosvg; কিছু না পেলে
    ``RasterBackendUnavailable`` (সৎ failure, ফাঁকা ছবি নয়)।
    """
    if scale <= 0 or scale > 4:
        raise ValueError("scale must be in (0, 4]")
    html_doc = render_html(recipe)
    svg_doc = render_svg(recipe)
    w, h = recipe.canvas.width, recipe.canvas.height

    if backend == "playwright":
        return _playwright_png(html_doc, w, h, scale)
    if backend == "cairosvg":
        return _cairosvg_png(svg_doc, w, h, scale)
    if backend != "auto":
        raise ValueError(f"unknown raster backend {backend!r}")

    errors: list[str] = []
    for name, fn in (("playwright", _playwright_png), ("cairosvg", _cairosvg_png)):
        try:
            doc = html_doc if name == "playwright" else svg_doc
            return fn(doc, w, h, scale)
        except ImportError as exc:
            errors.append(f"{name}: {exc}")
        except Exception as exc:  # backend present but broken (browser missing etc.)
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
    raise RasterBackendUnavailable(
        "no raster backend available — install playwright (with chromium) or "
        "cairosvg to export PNG/WebP; SVG/HTML rendering works without them. "
        + " | ".join(errors)
    )


# ---------------------------------------------------------------------------
# PNG pixel assertion — শুধু stdlib (zlib + struct)।
# ---------------------------------------------------------------------------


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _parse_png_chunks(data: bytes) -> tuple[dict[str, Any], bytes]:
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("not a PNG file (bad signature)")
    chunks: dict[str, Any] = {}
    idat = bytearray()
    offset = 8
    while offset + 8 <= len(data):
        (length,) = struct.unpack(">I", data[offset : offset + 4])
        ctype = data[offset + 4 : offset + 8].decode("latin-1")
        payload = data[offset + 8 : offset + 8 + length]
        offset += 12 + length  # length + type + data + crc
        if ctype == "IDAT":
            idat.extend(payload)
        else:
            chunks[ctype] = payload
        if ctype == "IEND":
            break
    if "IHDR" not in chunks:
        raise ValueError("PNG missing IHDR")
    return chunks, bytes(idat)


def png_has_visible_pixels(png: bytes) -> bool:
    """PNG decode করে দেখে কি পিক্সেল-তে আসল variance আছে (ফাঁকা/একরঙা নয়)।

    সব filter type (None/Sub/Up/Average/Paeth) unfilter করে — তাই এটা
    প্রকৃত assertion, শুধু file-size দেখা নয়।
    """
    chunks, idat = _parse_png_chunks(png)
    width, height, bit_depth, color_type, compression, filt, interlace = struct.unpack(
        ">IIBBBBB", chunks["IHDR"]
    )
    if bit_depth != 8 or color_type not in (0, 2, 4, 6):
        raise ValueError(
            f"unsupported PNG format: bit_depth={bit_depth} color_type={color_type}"
        )
    if compression != 0 or filt != 0 or interlace != 0:
        raise ValueError("compressed/interlaced PNG not supported by checker")
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
    stride = width * channels
    raw = zlib.decompress(idat)
    if len(raw) != (stride + 1) * height:
        raise ValueError("PNG data length mismatch")

    # unfilter (scanline-0 uses None for all; later rows per filter byte)
    out = bytearray(stride * height)
    prior = bytearray(stride)
    pos = 0
    for row in range(height):
        ftype = raw[pos]
        pos += 1
        line = bytearray(raw[pos : pos + stride])
        pos += stride
        if ftype == 1:  # Sub
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif ftype == 2:  # Up
            for i in range(stride):
                line[i] = (line[i] + prior[i]) & 0xFF
        elif ftype == 3:  # Average
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prior[i]) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                up = prior[i]
                upleft = prior[i - channels] if i >= channels else 0
                line[i] = (line[i] + _paeth(left, up, upleft)) & 0xFF
        elif ftype != 0:
            raise ValueError(f"unknown PNG filter type {ftype}")
        out[row * stride : (row + 1) * stride] = line
        prior = line

    # variance check: প্রথম channel-এ সত্যিকারের পার্থক্য আছে কিনা
    first = out[0::channels]
    lo, hi = min(first), max(first)
    if hi - lo > 2:
        return True
    # একই-রঙা হলেও অন্য channels দেখে নিই (উদা. সবুজ gradient)
    for ch in range(1, channels):
        sample = out[ch::channels]
        if max(sample) - min(sample) > 2:
            return True
    return False
