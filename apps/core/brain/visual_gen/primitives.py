"""Visual Primitives Library — ১৫টা deterministic, seed-driven SVG প্রিমিটিভ।

ইস্যু #7-এর ধাপ ১ (Visual Primitives Library): ``CrystallineOrb``,
``OrbitalRings``, ``ParticleConstellation``, ``AuroraBand``, ``MeshGradient``,
``GlassBanner`` সহ ১০–১৫টা reusable টেমপ্লেট। প্রতিটি প্রিমিটিভ:

  * শুধু stdlib + pure SVG string — কোনো asset, network, paid API নেই;
  * ``seed`` দিয়ে deterministic (একই recipe → একই output, যেকোনো দিন);
  * param spec এখানেই আছে — ``scene_recipe.validate_recipe`` সেটা দিয়ে
    strict validation করে (tiny model ভুল পাঠালে পথেই ধরা পড়ে)।

শুধু stdlib — কোনো বাইরের dependency নেই (bridge doctrine)।
"""

from __future__ import annotations

import html
import math
import random
from collections.abc import Callable
from typing import Any

# ---------------------------------------------------------------------------
# Palettes — mood → color। প্রতিটি palette প্রথম color = primary accent।
# ---------------------------------------------------------------------------
PALETTES: dict[str, list[str]] = {
    # ব্র্যান্ড default: SupremeAI sovereign (repo-র architecture green + gold)
    "sovereign": ["#34D399", "#F2C14E", "#2DD4BF", "#1B4332"],
    "aurora": ["#34D399", "#2DD4BF", "#60A5FA", "#A78BFA"],
    "sunset": ["#F2C14E", "#F59E0B", "#F97316", "#EF4444"],
    "ocean": ["#38BDF8", "#0EA5E9", "#22D3EE", "#2563EB"],
    "violet": ["#A78BFA", "#8B5CF6", "#C4B5FD", "#F2C14E"],
    "mono": ["#E9F2ED", "#A3B8AE", "#6E857B", "#33443D"],
    # ফুলের জন্য: গোলাপি পাপড়ি, সোনালি কেন্দ্র, সবুজ ডাঁটা/পাতা, লাল accent।
    "garden": ["#F472B6", "#F2C14E", "#34D399", "#EF4444"],
}

DEFAULT_PALETTE = "sovereign"


def resolve_palette(name_or_colors: str | list[str]) -> tuple[str, ...]:
    """Palette নাম বা hex list → hex tuple (``KeyError`` যদি নাম অচেনা)।"""
    if isinstance(name_or_colors, list):
        return tuple(name_or_colors)
    key = name_or_colors.strip().lower()
    if key not in PALETTES:
        raise KeyError(key)
    return tuple(PALETTES[key])


# ---------------------------------------------------------------------------
# Param specs: type / min / max / default। unknown key = validation error।
# ---------------------------------------------------------------------------
_PARAM = dict[str, Any]


def _spec(**kwargs: _PARAM) -> dict[str, _PARAM]:
    return kwargs


Float = {"type": "float"}
Int = {"type": "int"}
Bool = {"type": "bool"}


def _f(default: float, lo: float, hi: float) -> _PARAM:
    return {"type": "float", "default": default, "min": lo, "max": hi}


def _i(default: int, lo: int, hi: int) -> _PARAM:
    return {"type": "int", "default": default, "min": lo, "max": hi}


def _b(default: bool) -> _PARAM:
    return {"type": "bool", "default": default}


# ---------------------------------------------------------------------------
# Generators — সবই (w, h, palette, seed, params, uid) → SVG fragment।
# uid একই SVG-তে id-সংঘর্ষ রোধে (layer একাধিক হলেও নিরাপদ)।
# ---------------------------------------------------------------------------


def _crystalline_orb(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """জ্বলন্ত crystal orb — radial glow, facet chords, soft halo."""
    cx, cy = p["cx_frac"] * w, p["cy_frac"] * h
    r = p["radius_frac"] * min(w, h)
    primary, secondary, tertiary = pal[0], pal[1 % len(pal)], pal[2 % len(pal)]
    parts: list[str] = [
        (
            f'<radialGradient id="{uid}g" cx="38%" cy="32%" r="75%">'
            f'<stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.95"/>'
            f'<stop offset="34%" stop-color="{primary}"/>'
            f'<stop offset="78%" stop-color="{secondary}" stop-opacity="0.85"/>'
            f'<stop offset="100%" stop-color="{tertiary}" stop-opacity="0.25"/>'
            f"</radialGradient>"
        ),
        (
            f'<radialGradient id="{uid}h" cx="50%" cy="50%" r="50%">'
            f'<stop offset="60%" stop-color="{primary}" stop-opacity="0"/>'
            f'<stop offset="100%" stop-color="{primary}" stop-opacity="0.55"/>'
            f"</radialGradient>"
        ),
    ]
    if p["glow"]:
        parts.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 1.9:.1f}" fill="url(#{uid}h)"/>'
        )
    parts.append(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="url(#{uid}g)"/>'
    )
    # Facet chords — crystal ভাব (কেন্দ্র থেকে কোণ-বিন্দু, seeded rotation)
    rnd = random.Random(seed)
    rotation = rnd.uniform(0, math.tau)
    facets = p["facets"]
    points = []
    for k in range(facets):
        a = rotation + math.tau * k / facets
        points.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    for k in range(0, facets, 2):
        x1, y1 = points[k]
        x2, y2 = points[(k + 1) % facets]
        parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="#FFFFFF" stroke-opacity="0.35" stroke-width="1.2"/>'
        )
        parts.append(
            f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="#FFFFFF" stroke-opacity="0.16" stroke-width="0.9"/>'
        )
    # Specular highlight
    parts.append(
        f'<ellipse cx="{cx - r * 0.34:.1f}" cy="{cy - r * 0.4:.1f}" '
        f'rx="{r * 0.22:.1f}" ry="{r * 0.13:.1f}" fill="#FFFFFF" fill-opacity="0.75" '
        f'transform="rotate(-28 {cx - r * 0.34:.1f} {cy - r * 0.4:.1f})"/>'
    )
    return "".join(parts)


def _orbital_rings(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """Tilted orbital rings + একটা যাত্রী গ্রহ-বিন্দু।"""
    cx, cy = w / 2, h / 2
    rings = p["rings"]
    radius = p["radius_frac"] * min(w, h)
    tilt = math.radians(p["tilt_deg"])
    sw = p["ring_width"]
    rnd = random.Random(seed + 7)
    parts: list[str] = []
    for i in range(rings):
        color = pal[i % len(pal)]
        rx = radius * (0.55 + 0.45 * i / max(rings - 1, 1))
        ry = rx * max(math.cos(tilt), 0.12)
        rot = (i * 360 / rings) + rnd.uniform(-8, 8)
        opacity = 0.35 + 0.55 * (i + 1) / rings
        parts.append(
            f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" '
            f'fill="none" stroke="{color}" stroke-opacity="{opacity:.2f}" '
            f'stroke-width="{sw}" transform="rotate({rot:.1f} {cx:.1f} {cy:.1f})"/>'
        )
        if i == rings - 1:  # বাইরের রিংয়ে গ্রহ
            a = rnd.uniform(0, math.tau)
            px = cx + rx * math.cos(a)
            py = cy + ry * math.sin(a)
            parts.append(
                f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{max(sw * 1.6, 4):.1f}" '
                f'fill="{color}"/>'
            )
            parts.append(
                f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{max(sw * 3.4, 9):.1f}" '
                f'fill="none" stroke="{color}" stroke-opacity="0.4" stroke-width="1.4"/>'
            )
    parts.append(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{radius * 0.14:.1f}" fill="{pal[0]}" '
        f'fill-opacity="0.9"/>'
    )
    return "".join(parts)


def _particle_constellation(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """তারকা-জাল: বিন্দু + সংলগ্ন রেখা (সীমিত দূরত্বে), deterministic।"""
    rnd = random.Random(seed)
    n = p["count"]
    link_max = p["link_frac"] * math.hypot(w, h)
    dot_r = p["dot_frac"] * min(w, h)
    pts = [(rnd.uniform(0, w), rnd.uniform(0, h)) for _ in range(n)]
    parts: list[str] = []
    for i in range(n):
        for j in range(i + 1, n):
            d = math.hypot(pts[i][0] - pts[j][0], pts[i][1] - pts[j][1])
            if d < link_max:
                opacity = (1 - d / link_max) * 0.55
                parts.append(
                    f'<line x1="{pts[i][0]:.1f}" y1="{pts[i][1]:.1f}" '
                    f'x2="{pts[j][0]:.1f}" y2="{pts[j][1]:.1f}" '
                    f'stroke="{pal[0]}" stroke-opacity="{opacity:.2f}" stroke-width="1"/>'
                )
    for k, (x, y) in enumerate(pts):
        color = pal[k % len(pal)]
        r = dot_r * rnd.uniform(0.7, 1.5)
        parts.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{color}" '
            f'fill-opacity="{rnd.uniform(0.55, 1.0):.2f}"/>'
        )
    return "".join(parts)


def _aurora_band(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """Aurora টেনেল — sine পথে gradient band + blur (feGaussianBlur)।"""
    bands = p["bands"]
    amp = p["amp"] * h * 0.18
    blur = p["blur"]
    rnd = random.Random(seed + 13)
    parts: list[str] = [
        f'<filter id="{uid}b" x="-20%" y="-40%" width="140%" height="180%">'
        f'<feGaussianBlur stdDeviation="{blur}"/></filter>'
    ]
    steps = 42
    for b in range(bands):
        color = pal[b % len(pal)]
        base_y = h * (0.3 + 0.4 * b / max(bands - 1, 1)) + rnd.uniform(-h * 0.06, h * 0.06)
        phase = rnd.uniform(0, math.tau)
        freq = rnd.uniform(1.4, 2.6)
        thickness = h * rnd.uniform(0.07, 0.15)
        top: list[str] = []
        bottom: list[str] = []
        for s in range(steps + 1):
            x = w * s / steps
            y = base_y + amp * math.sin(phase + freq * math.tau * s / steps)
            top.append(f"{x:.1f},{y:.1f}")
            bottom.append(f"{x:.1f},{y + thickness:.1f}")
        poly = " ".join(top) + " " + " ".join(reversed(bottom))
        parts.append(
            f'<polygon points="{poly}" fill="{color}" fill-opacity="0.5" '
            f'filter="url(#{uid}b)"/>'
        )
    return "".join(parts)


def _mesh_gradient(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """Mesh gradient — আলাদা আলাদা blurred রঙের দাগ মিলে কাপড়ের মতো।"""
    blobs = p["blobs"]
    blur = p["blur"]
    rnd = random.Random(seed + 29)
    parts: list[str] = [
        f'<filter id="{uid}m" x="-30%" y="-30%" width="160%" height="160%">'
        f'<feGaussianBlur stdDeviation="{blur}"/></filter>'
    ]
    for i in range(blobs):
        color = pal[i % len(pal)]
        cx = rnd.uniform(w * 0.1, w * 0.9)
        cy = rnd.uniform(h * 0.1, h * 0.9)
        r = rnd.uniform(min(w, h) * 0.24, min(w, h) * 0.5)
        parts.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{color}" '
            f'fill-opacity="{rnd.uniform(0.45, 0.8):.2f}" filter="url(#{uid}m)"/>'
        )
    return "".join(parts)


def _glass_banner(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """Frosted glass card — highlight border, label, sublabel (UI banner)।"""
    x = p["x_frac"] * w
    y = p["y_frac"] * h
    bw = p["w_frac"] * w
    bh = p["h_frac"] * h
    radius = p["radius"]
    label = html.escape(str(p.get("label", "SupremeAI"))[:40])
    sublabel = html.escape(str(p.get("sublabel", ""))[:60])
    parts: list[str] = [
        (
            f'<linearGradient id="{uid}g" x1="0" y1="0" x2="0" y2="1">'
            f'<stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.16"/>'
            f'<stop offset="100%" stop-color="#FFFFFF" stop-opacity="0.05"/>'
            f"</linearGradient>"
        ),
        (
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
            f'rx="{radius}" fill="url(#{uid}g)" stroke="#FFFFFF" '
            f'stroke-opacity="0.3" stroke-width="1.4"/>'
        ),
        # উপরের highlight line — glass edge
        (
            f'<line x1="{x + radius * 0.6:.1f}" y1="{y + 1.5:.1f}" '
            f'x2="{x + bw - radius * 0.6:.1f}" y2="{y + 1.5:.1f}" '
            f'stroke="#FFFFFF" stroke-opacity="0.65" stroke-width="2" '
            f'stroke-linecap="round"/>'
        ),
        # accent dot
        (
            f'<circle cx="{x + bh * 0.3:.1f}" cy="{y + bh * 0.5:.1f}" '
            f'r="{bh * 0.11:.1f}" fill="{pal[0]}"/>'
        ),
        (
            f'<text x="{x + bh * 0.52:.1f}" y="{y + bh * 0.46:.1f}" '
            f'font-family="Inter, Segoe UI, sans-serif" '
            f'font-size="{bh * 0.26:.1f}" font-weight="700" fill="#FFFFFF">{label}</text>'
        ),
    ]
    if sublabel:
        parts.append(
            f'<text x="{x + bh * 0.52:.1f}" y="{y + bh * 0.76:.1f}" '
            f'font-family="Inter, Segoe UI, sans-serif" '
            f'font-size="{bh * 0.16:.1f}" fill="#FFFFFF" fill-opacity="0.72">'
            f"{sublabel}</text>"
        )
    return "".join(parts)


def _wave_field(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """স্তরযুক্ত তরঙ্গ-ক্ষেত্র — সমুদ্র/অডিও-ভাইজ্যুয়াল ব্যাকগ্রাউন্ড।"""
    waves = p["waves"]
    amp = p["amp"] * h * 0.12
    rnd = random.Random(seed + 3)
    parts: list[str] = []
    steps = 60
    for i in range(waves):
        color = pal[i % len(pal)]
        base_y = h * (0.35 + 0.42 * i / max(waves - 1, 1))
        freq = rnd.uniform(1.5, 3.5)
        phase = rnd.uniform(0, math.tau)
        pts = []
        for s in range(steps + 1):
            x = w * s / steps
            y = base_y + amp * math.sin(phase + freq * math.tau * s / steps) * (
                0.6 + 0.4 * math.sin(i + 1)
            )
            pts.append(f"{x:.1f},{y:.1f}")
        parts.append(
            f'<polyline points="{" ".join(pts)}" fill="none" stroke="{color}" '
            f'stroke-opacity="{0.85 - 0.1 * i:.2f}" stroke-width="{2.6 - 0.2 * i:.1f}" '
            f'stroke-linecap="round"/>'
        )
    return "".join(parts)


def _grid_flux(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """Grid + একটা জ্বলন্ত accent রেখা — tech/dashboard ব্যাকগ্রাউন্ড।"""
    step = p["step"]
    parts: list[str] = []
    for x in range(0, w + 1, step):
        parts.append(
            f'<line x1="{x}" y1="0" x2="{x}" y2="{h}" stroke="#FFFFFF" '
            f'stroke-opacity="0.055" stroke-width="1"/>'
        )
    for y in range(0, h + 1, step):
        parts.append(
            f'<line x1="0" y1="{y}" x2="{w}" y2="{y}" stroke="#FFFFFF" '
            f'stroke-opacity="0.055" stroke-width="1"/>'
        )
    if p["glow_line"]:
        accent_y = h * p["accent_frac"]
        parts.append(
            f'<line x1="0" y1="{accent_y:.1f}" x2="{w}" y2="{accent_y:.1f}" '
            f'stroke="{pal[0]}" stroke-width="2.2" stroke-opacity="0.9"/>'
        )
        parts.append(
            f'<line x1="0" y1="{accent_y:.1f}" x2="{w}" y2="{accent_y:.1f}" '
            f'stroke="{pal[0]}" stroke-width="9" stroke-opacity="0.18"/>'
        )
        rnd = random.Random(seed + 5)
        for _ in range(5):
            nx = rnd.randrange(0, w + 1, step)
            parts.append(
                f'<circle cx="{nx}" cy="{accent_y:.1f}" r="3.4" fill="{pal[0]}"/>'
            )
    return "".join(parts)


def _contour_lines(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """Topographic contours — ঘূর্ণায়মান বৃত্তচাপ, seeded jitter।"""
    count = p["count"]
    jitter = p["jitter"]
    cx, cy = w / 2, h / 2
    rnd = random.Random(seed + 11)
    harmonics = [(rnd.uniform(0.4, 1.6), rnd.uniform(0, math.tau)) for _ in range(3)]
    parts: list[str] = []
    steps = 90
    max_r = min(w, h) * 0.46
    for i in range(count):
        base_r = max_r * (i + 1) / count
        color = pal[i % len(pal)]
        pts = []
        for s in range(steps):
            a = math.tau * s / steps
            wobble = 1.0
            for k, (freq, ph) in enumerate(harmonics):
                wobble += jitter * 0.1 * math.sin(freq * (k + 1) * a + ph + i * 0.35)
            r = base_r * wobble
            x = cx + r * math.cos(a) * (w / min(w, h))
            y = cy + r * math.sin(a) * (h / min(w, h))
            pts.append(f"{x:.1f},{y:.1f}")
        parts.append(
            f'<polygon points="{" ".join(pts)}" fill="none" stroke="{color}" '
            f'stroke-opacity="{0.28 + 0.5 * (i + 1) / count:.2f}" stroke-width="1.6"/>'
        )
    return "".join(parts)


def _noise_cloud(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """Fractal noise cloud — feTurbulence + tint (মেঘ/কুয়াশা/texture)।"""
    base_freq = p["base_freq"]
    opacity = p["opacity"]
    seed_val = (seed % 90) + 1
    return (
        f'<filter id="{uid}n" x="0" y="0" width="100%" height="100%">'
        f'<feTurbulence type="fractalNoise" baseFrequency="{base_freq}" '
        f'numOctaves="4" seed="{seed_val}" result="t"/>'
        f'<feColorMatrix in="t" type="matrix" values="'
        f"0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  "
        f"0.9 0.5 0.2 0 0\"/>"
        f'<feComposite operator="in" in2="SourceGraphic"/></filter>'
        f'<rect width="{w}" height="{h}" fill="{pal[0]}" '
        f'fill-opacity="{opacity}" filter="url(#{uid}n)"/>'
        f'<rect width="{w}" height="{h}" fill="{pal[3 % len(pal)]}" '
        f'fill-opacity="{opacity * 0.35:.2f}" filter="url(#{uid}n)" '
        f'style="mix-blend-mode:screen"/>'
    )


def _data_bars(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """Bar chart primitive — dashboard/banner এর জন্য seeded values।"""
    bars = p["bars"]
    gap = p["gap_frac"] * w / (bars + 1)
    usable = w - gap * (bars + 1)
    bw = usable / bars
    rnd = random.Random(seed + 17)
    parts: list[str] = [
        (
            f'<linearGradient id="{uid}b" x1="0" y1="0" x2="0" y2="1">'
            f'<stop offset="0%" stop-color="{pal[0]}"/>'
            f'<stop offset="100%" stop-color="{pal[0]}" stop-opacity="0.25"/>'
            f"</linearGradient>"
        )
    ]
    baseline = h * 0.88
    for i in range(bars):
        frac = rnd.uniform(0.28, 1.0)
        bh = (baseline - h * 0.12) * frac
        x = gap + i * (bw + gap)
        parts.append(
            f'<rect x="{x:.1f}" y="{baseline - bh:.1f}" width="{bw:.1f}" '
            f'height="{bh:.1f}" rx="{min(bw * 0.22, 8):.1f}" '
            f'fill="url(#{uid}b)"/>'
        )
        if i == int(bars * 0.7):  # highlight bar
            parts.append(
                f'<rect x="{x:.1f}" y="{baseline - bh:.1f}" width="{bw:.1f}" '
                f'height="4" rx="2" fill="{pal[1 % len(pal)]}"/>'
            )
    parts.append(
        f'<line x1="{gap * 0.5:.1f}" y1="{baseline:.1f}" x2="{w - gap * 0.5:.1f}" '
        f'y2="{baseline:.1f}" stroke="#FFFFFF" stroke-opacity="0.25" stroke-width="1.5"/>'
    )
    for gy in (0.3, 0.55):
        parts.append(
            f'<line x1="{gap * 0.5:.1f}" y1="{h * gy:.1f}" x2="{w - gap * 0.5:.1f}" '
            f'y2="{h * gy:.1f}" stroke="#FFFFFF" stroke-opacity="0.08" '
            f'stroke-width="1" stroke-dasharray="5 7"/>'
        )
    return "".join(parts)


def _flow_diagram(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """Nodes + edges flow diagram — architecture/diagram ব্যানার।"""
    nodes = p["nodes"]
    parts: list[str] = []
    margin_x = w * 0.08
    usable_w = w - 2 * margin_x
    node_w = min(usable_w / nodes * 0.72, h * 0.42)
    node_h = h * 0.2
    gap = (usable_w - nodes * node_w) / max(nodes - 1, 1)
    cy = h / 2
    positions = []
    for i in range(nodes):
        x = margin_x + i * (node_w + gap)
        positions.append((x, cy - node_h / 2))
    # edges first (behind)
    for i in range(nodes - 1):
        x1 = positions[i][0] + node_w
        y1 = cy
        x2 = positions[i + 1][0]
        parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y1:.1f}" '
            f'stroke="{pal[i % len(pal)]}" stroke-opacity="0.7" stroke-width="2" '
            f'stroke-dasharray="6 5"/>'
        )
        parts.append(
            f'<polygon points="{x2:.1f},{y1:.1f} {x2 - 8:.1f},{y1 - 4.5:.1f} '
            f'{x2 - 8:.1f},{y1 + 4.5:.1f}" fill="{pal[i % len(pal)]}" '
            f'fill-opacity="0.85"/>'
        )
    for i, (x, y) in enumerate(positions):
        color = pal[i % len(pal)]
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{node_w:.1f}" '
            f'height="{node_h:.1f}" rx="10" fill="#FFFFFF" fill-opacity="0.07" '
            f'stroke="{color}" stroke-width="1.8"/>'
        )
        parts.append(
            f'<circle cx="{x + node_w / 2:.1f}" cy="{cy:.1f}" r="4.5" fill="{color}"/>'
        )
    return "".join(parts)


def _sunburst(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """রশ্মি-বিস্ফোরণ — কেন্দ্র থেকে বিকিরিত কোণ, energy/emblem ভাব।"""
    rays = p["rays"]
    inner = p["inner_frac"] * min(w, h)
    cx, cy = w / 2, h / 2
    rnd = random.Random(seed + 23)
    offset = rnd.uniform(0, math.tau)
    parts: list[str] = []
    for i in range(rays):
        a0 = offset + math.tau * i / rays
        half = math.tau / rays * 0.36
        r_out = math.hypot(w, h)
        x1 = cx + inner * math.cos(a0 - half)
        y1 = cy + inner * math.sin(a0 - half)
        x2 = cx + r_out * math.cos(a0 - half * 0.5)
        y2 = cy + r_out * math.sin(a0 - half * 0.5)
        x3 = cx + r_out * math.cos(a0 + half * 0.5)
        y3 = cy + r_out * math.sin(a0 + half * 0.5)
        x4 = cx + inner * math.cos(a0 + half)
        y4 = cy + inner * math.sin(a0 + half)
        color = pal[i % len(pal)]
        opacity = 0.5 if i % 2 else 0.85
        parts.append(
            f'<polygon points="{x1:.1f},{y1:.1f} {x2:.1f},{y2:.1f} '
            f'{x3:.1f},{y3:.1f} {x4:.1f},{y4:.1f}" fill="{color}" '
            f'fill-opacity="{opacity}"/>'
        )
    parts.append(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{inner * 0.62:.1f}" '
        f'fill="{pal[0]}" fill-opacity="0.95"/>'
    )
    parts.append(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{inner * 0.4:.1f}" '
        f'fill="#FFFFFF" fill-opacity="0.9"/>'
    )
    return "".join(parts)


def _shade(hex_color: str, factor: float) -> str:
    """#RRGGBB-কে factor-গুণে গাঢ়/হালকা করা — scene-এর গভীর dusk রঙ palette থেকে গড়তে।"""
    value = hex_color.lstrip("#")
    r, g, b = (int(value[i : i + 2], 16) for i in (0, 2, 4))
    return f"#{min(255, int(r * factor)):02X}{min(255, int(g * factor)):02X}{min(255, int(b * factor)):02X}"


def _sunset_scene(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """সূর্যাস্তের দৃশ্য (#3277) — আকাশের gradient, দিগন্তে ডুবন্ত সূর্য + glow, দূরের
    পাহাড়ের silhouette, পানি ও সূর্যের reflection (বা জমি), মেঘের নরম band, পাখি।
    সমস্ত অবস্থান seed-deterministic; রঙ সব palette থেকে (কোনো hardcoded mood নয়)।"""
    rnd = random.Random(seed + 41)
    horizon = p["horizon_frac"] * h
    sun_x = w * (0.5 + rnd.uniform(-0.08, 0.08))
    sun_r = p["sun_size_frac"] * min(w, h)
    sun_y = horizon - p["sun_lift"] * h
    gold, amber, orange, red = (pal[i % len(pal)] for i in range(4))
    deep = _shade(red, 0.22)  # আকাশের শীর্ষ — গাঢ় dusk
    dusk = _shade(orange, 0.45)
    ridge_far, ridge_near = _shade(deep, 1.6), _shade(deep, 1.1)
    water_deep = _shade(red, 0.18)
    ink = _shade(deep, 0.6)
    parts: list[str] = []

    # ১) আকাশ — উপরে গাঢ়, দিগন্তের দিকে সোনালি।
    parts.append(
        f'<linearGradient id="{uid}sky" x1="0" y1="0" x2="0" y2="{horizon:.1f}" '
        f'gradientUnits="userSpaceOnUse">'
        f'<stop offset="0" stop-color="{deep}"/>'
        f'<stop offset="0.55" stop-color="{dusk}"/>'
        f'<stop offset="0.82" stop-color="{orange}"/>'
        f'<stop offset="1" stop-color="{gold}"/></linearGradient>'
    )
    parts.append(f'<rect width="{w}" height="{horizon:.1f}" fill="url(#{uid}sky)"/>')

    # ২) সূর্য — দিগন্তে clip: নিচের অংশ "ডুবে যায়" (আসল setting-sun ভাব)।
    parts.append(
        f'<clipPath id="{uid}skyclip"><rect width="{w}" height="{horizon:.1f}"/></clipPath>'
    )
    parts.append(
        f'<g clip-path="url(#{uid}skyclip)">'
        f'<radialGradient id="{uid}glow" cx="50%" cy="50%" r="50%">'
        f'<stop offset="0" stop-color="{gold}" stop-opacity="0.9"/>'
        f'<stop offset="0.4" stop-color="{amber}" stop-opacity="0.45"/>'
        f'<stop offset="1" stop-color="{orange}" stop-opacity="0"/></radialGradient>'
        f'<circle cx="{sun_x:.1f}" cy="{sun_y:.1f}" r="{sun_r * 3.4:.1f}" fill="url(#{uid}glow)"/>'
        f'<radialGradient id="{uid}disk" cx="50%" cy="35%" r="65%">'
        f'<stop offset="0" stop-color="#FFF7E0"/>'
        f'<stop offset="0.55" stop-color="{gold}"/>'
        f'<stop offset="1" stop-color="{amber}"/></radialGradient>'
        f'<circle cx="{sun_x:.1f}" cy="{sun_y:.1f}" r="{sun_r:.1f}" fill="url(#{uid}disk)"/>'
        f"</g>"
    )

    # ৩) মেঘ — নরম band: ফিল্টার-নির্ভরতা নয়, ৩টি স্তরের ক্রমহ্রাসমান opacity-র ellipse
    #    (feGaussianBlur-নির্ভর আঁকা কিছু renderer-এ hard-edge হয়ে যায়)।
    for i in range(p["clouds"]):
        cx = w * rnd.uniform(0.05, 0.95)
        cy = horizon * rnd.uniform(0.18, 0.62)
        cw = w * rnd.uniform(0.18, 0.42)
        ch = cw * rnd.uniform(0.05, 0.08)
        tone = amber if i % 2 else red
        for scale, opacity in ((1.0, 0.10), (0.72, 0.14), (0.42, 0.22)):
            parts.append(
                f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{cw * scale / 2:.1f}" '
                f'ry="{ch * scale:.1f}" fill="{tone}" fill-opacity="{opacity}"/>'
            )

    # ৪) পাখি — ছোট "v" stroke।
    for _ in range(p["birds"]):
        bx = w * rnd.uniform(0.15, 0.85)
        by = horizon * rnd.uniform(0.25, 0.7)
        s = min(w, h) * rnd.uniform(0.008, 0.014)
        parts.append(
            f'<path d="M{bx - s:.1f},{by:.1f} q{s / 2:.1f},{-s:.1f} {s:.1f},0 '
            f'q{s / 2:.1f},{-s:.1f} {s:.1f},0" fill="none" stroke="{ink}" '
            f'stroke-width="{max(1.0, s * 0.28):.1f}" stroke-linecap="round"/>'
        )

    # ৫) দূরের পাহাড় — দুটি seeded ridge silhouette, দিগন্তের ঠিক উপরে।
    if p["hills"]:
        for k, (tone, amp) in enumerate(((ridge_far, 0.10), (ridge_near, 0.055))):
            phase = rnd.uniform(0, math.tau)
            points = []
            for i in range(13):
                x = w * i / 12
                lift = h * amp * (0.5 + 0.5 * math.sin(phase + i * 1.7 + k)) * rnd.uniform(0.6, 1.0)
                points.append(f"{x:.1f},{horizon - lift:.1f}")
            parts.append(
                f'<polygon points="0,{horizon:.1f} {" ".join(points)} {w},{horizon:.1f}" '
                f'fill="{tone}"/>'
            )

    # ৬) দিগন্তের নিচে — পানি (সূর্যের reflection streaks) অথবা জমি।
    below = h - horizon
    if p["water"]:
        parts.append(
            f'<linearGradient id="{uid}wa" x1="0" y1="{horizon:.1f}" x2="0" y2="{h}" '
            f'gradientUnits="userSpaceOnUse">'
            f'<stop offset="0" stop-color="{orange}"/>'
            f'<stop offset="0.25" stop-color="{red}"/>'
            f'<stop offset="1" stop-color="{water_deep}"/></linearGradient>'
        )
        parts.append(
            f'<rect y="{horizon:.1f}" width="{w}" height="{below:.1f}" fill="url(#{uid}wa)"/>'
        )
        streaks = p["streaks"]
        for i in range(streaks):
            t = i / max(1, streaks - 1)
            # বাংলা: সমান সোপান নয় — দূরত্ব ও প্রস্থে সামান্য এলোমেলো ভাব, আসল ঢেউয়ের মতো।
            y = horizon + below * (0.04 + 0.92 * t) + rnd.uniform(-1, 1) * below * 0.012
            half = sun_r * (1.2 + 2.6 * t) * rnd.uniform(0.6, 1.0)
            parts.append(
                f'<rect x="{sun_x - half + rnd.uniform(-1, 1) * half * 0.15:.1f}" y="{y:.1f}" '
                f'width="{2 * half:.1f}" '
                f'height="{max(1.5, below * 0.012):.1f}" fill="{gold if i % 2 else amber}" '
                f'fill-opacity="{0.55 * (1 - 0.6 * t):.2f}"/>'
            )
        for _ in range(14):  # বিক্ষিপ্ত ঢেউ-ঝিলিক
            parts.append(
                f'<rect x="{w * rnd.uniform(0.02, 0.9):.1f}" '
                f'y="{horizon + below * rnd.uniform(0.05, 0.95):.1f}" '
                f'width="{w * rnd.uniform(0.03, 0.12):.1f}" height="1.6" '
                f'fill="{_shade(gold, 0.9)}" fill-opacity="0.18"/>'
            )
    else:
        parts.append(
            f'<linearGradient id="{uid}la" x1="0" y1="{horizon:.1f}" x2="0" y2="{h}" '
            f'gradientUnits="userSpaceOnUse">'
            f'<stop offset="0" stop-color="{ridge_near}"/>'
            f'<stop offset="1" stop-color="{water_deep}"/></linearGradient>'
        )
        parts.append(
            f'<rect y="{horizon:.1f}" width="{w}" height="{below:.1f}" fill="url(#{uid}la)"/>'
        )
    return "".join(parts)


def _hex_field(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """Hexagon জাল — honeycomb texture, কিছু cell রঙা (seeded)।"""
    size = p["size"]
    rnd = random.Random(seed + 31)
    dx = size * math.sqrt(3)
    dy = size * 1.5
    parts: list[str] = []
    row = 0
    y = -size
    while y < h + size:
        x0 = -size + (dx / 2 if row % 2 else 0)
        x = x0
        while x < w + size:
            pts = []
            for k in range(6):
                a = math.pi / 6 + math.tau * k / 6
                pts.append(f"{x + size * math.cos(a):.1f},{y + size * math.sin(a):.1f}")
            filled = rnd.random() < 0.14
            if filled:
                color = pal[rnd.randrange(len(pal))]
                parts.append(
                    f'<polygon points="{" ".join(pts)}" fill="{color}" '
                    f'fill-opacity="0.4" stroke="{color}" stroke-opacity="0.7" '
                    f'stroke-width="1.2"/>'
                )
            else:
                parts.append(
                    f'<polygon points="{" ".join(pts)}" fill="none" '
                    f'stroke="#FFFFFF" stroke-opacity="0.1" stroke-width="1"/>'
                )
            x += dx
        y += dy
        row += 1
    return "".join(parts)



def _flower_bloom(
    w: int, h: int, pal: tuple[str, ...], seed: int, p: dict, uid: str
) -> str:
    """শৈলীকৃত ফুল — পাপড়ি-চক্র + সোনালি কেন্দ্র + ডাঁটা/পাতা (seeded sway)।"""
    petal_c = pal[0]
    gold_c = pal[1 % len(pal)]
    leaf_c = pal[2 % len(pal)]
    accent_c = pal[3 % len(pal)]
    cx, cy = p["cx_frac"] * w, p["cy_frac"] * h
    bloom_r = p["bloom_frac"] * min(w, h)
    rnd = random.Random(seed + 37)
    rotation = rnd.uniform(0, math.tau)
    parts: list[str] = []
    if p["stem"]:
        sway = rnd.uniform(-0.3, 0.3) * bloom_r
        base_x, base_y = cx + sway, h * 0.99
        start_y = cy + bloom_r * 0.45
        mid_x, mid_y = cx + sway * 0.3, (start_y + base_y) / 2
        stem_w = max(bloom_r * 0.07, 2.0)
        parts.append(
            f'<path d="M {cx:.1f} {start_y:.1f} Q {mid_x:.1f} {mid_y:.1f} '
            f'{base_x:.1f} {base_y:.1f}" fill="none" stroke="{leaf_c}" '
            f'stroke-width="{stem_w:.1f}" stroke-linecap="round"/>'
        )
        leaf_r = bloom_r * 0.32
        for side, frac in ((-1, 0.38), (1, 0.58)):
            lx = mid_x + side * leaf_r * 0.9
            ly = start_y + (base_y - start_y) * frac
            parts.append(
                f'<ellipse cx="{lx:.1f}" cy="{ly:.1f}" rx="{leaf_r:.1f}" '
                f'ry="{leaf_r * 0.42:.1f}" fill="{leaf_c}" fill-opacity="0.85" '
                f'transform="rotate({side * -32:.1f} {lx:.1f} {ly:.1f})"/>'
            )
    petals = p["petals"]
    for i in range(petals):
        a = rotation + math.tau * i / petals
        dist = bloom_r * 0.62
        px = cx + dist * math.cos(a)
        py = cy + dist * math.sin(a)
        # petal ellipse-এর লম্বা অক্ষ রশ্মির দিকে (rotate by angle)।
        rx = bloom_r * 0.44 * rnd.uniform(0.9, 1.1)
        parts.append(
            f'<ellipse cx="{px:.1f}" cy="{py:.1f}" rx="{rx:.1f}" '
            f'ry="{rx * 0.52:.1f}" fill="{petal_c}" fill-opacity="0.92" '
            f'transform="rotate({math.degrees(a):.1f} {px:.1f} {py:.1f})"/>'
        )
    inner = max(petals - 2, 3)
    for i in range(inner):
        a = rotation + math.tau * (i + 0.5) / inner
        dist = bloom_r * 0.34
        px = cx + dist * math.cos(a)
        py = cy + dist * math.sin(a)
        rx = bloom_r * 0.30
        parts.append(
            f'<ellipse cx="{px:.1f}" cy="{py:.1f}" rx="{rx:.1f}" '
            f'ry="{rx * 0.55:.1f}" fill="{accent_c}" fill-opacity="0.8" '
            f'transform="rotate({math.degrees(a):.1f} {px:.1f} {py:.1f})"/>'
        )
    center_r = bloom_r * 0.30
    parts.append(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{center_r:.1f}" fill="{gold_c}"/>'
    )
    for _ in range(7):
        da = rnd.uniform(0, math.tau)
        dr = rnd.uniform(0, center_r * 0.7)
        dx = cx + dr * math.cos(da)
        dy = cy + dr * math.sin(da)
        parts.append(
            f'<circle cx="{dx:.1f}" cy="{dy:.1f}" r="{max(center_r * 0.14, 1.5):.1f}" '
            f'fill="{accent_c}" fill-opacity="0.45"/>'
        )
    return "".join(parts)

# ---------------------------------------------------------------------------
# Registry — name → {fn, params}। scene_recipe validation এটাই সত্য মানে।
# ---------------------------------------------------------------------------
PRIMITIVES: dict[str, dict[str, Any]] = {
    "crystalline_orb": {
        "fn": _crystalline_orb,
        "params": {
            "radius_frac": _f(0.26, 0.05, 0.5),
            "cx_frac": _f(0.5, 0.0, 1.0),
            "cy_frac": _f(0.5, 0.0, 1.0),
            "facets": _i(9, 3, 24),
            "glow": _b(True),
        },
    },
    "orbital_rings": {
        "fn": _orbital_rings,
        "params": {
            "rings": _i(4, 2, 8),
            "radius_frac": _f(0.36, 0.1, 0.55),
            "tilt_deg": _f(24.0, 0.0, 80.0),
            "ring_width": _f(2.4, 1.0, 12.0),
        },
    },
    "particle_constellation": {
        "fn": _particle_constellation,
        "params": {
            "count": _i(60, 10, 220),
            "link_frac": _f(0.11, 0.03, 0.4),
            "dot_frac": _f(0.006, 0.002, 0.02),
        },
    },
    "aurora_band": {
        "fn": _aurora_band,
        "params": {
            "bands": _i(3, 1, 6),
            "amp": _f(0.6, 0.0, 1.0),
            "blur": _f(16.0, 0.0, 40.0),
        },
    },
    "mesh_gradient": {
        "fn": _mesh_gradient,
        "params": {
            "blobs": _i(5, 3, 8),
            "blur": _f(70.0, 20.0, 120.0),
        },
    },
    "glass_banner": {
        "fn": _glass_banner,
        "params": {
            "x_frac": _f(0.18, 0.0, 0.9),
            "y_frac": _f(0.36, 0.0, 0.9),
            "w_frac": _f(0.64, 0.1, 0.96),
            "h_frac": _f(0.28, 0.08, 0.8),
            "radius": _f(18.0, 0.0, 60.0),
            "label": {"type": "str", "default": "SupremeAI", "max_len": 40},
            "sublabel": {"type": "str", "default": "", "max_len": 60},
        },
    },
    "wave_field": {
        "fn": _wave_field,
        "params": {"waves": _i(5, 2, 10), "amp": _f(0.7, 0.1, 1.5)},
    },
    "grid_flux": {
        "fn": _grid_flux,
        "params": {
            "step": _i(48, 20, 140),
            "glow_line": _b(True),
            "accent_frac": _f(0.62, 0.05, 0.95),
        },
    },
    "contour_lines": {
        "fn": _contour_lines,
        "params": {"count": _i(10, 4, 24), "jitter": _f(0.6, 0.0, 1.5)},
    },
    "noise_cloud": {
        "fn": _noise_cloud,
        "params": {
            "base_freq": _f(0.012, 0.002, 0.06),
            "opacity": _f(0.5, 0.05, 1.0),
        },
    },
    "data_bars": {
        "fn": _data_bars,
        "params": {"bars": _i(9, 4, 18), "gap_frac": _f(0.5, 0.1, 1.5)},
    },
    "flow_diagram": {
        "fn": _flow_diagram,
        "params": {"nodes": _i(4, 3, 7)},
    },
    # বাংলা (#3277): scene primitive — abstract sunburst-এর আগে register, যাতে tie-তে দৃশ্য জিতে।
    "sunset_scene": {
        "fn": _sunset_scene,
        "params": {
            "horizon_frac": _f(0.58, 0.35, 0.8),
            "sun_lift": _f(0.07, 0.0, 0.45),
            "sun_size_frac": _f(0.09, 0.04, 0.2),
            "water": _b(True),
            "hills": _b(True),
            "clouds": _i(3, 0, 6),
            "birds": _i(3, 0, 7),
            "streaks": _i(9, 3, 20),
        },
    },
    "sunburst": {
        "fn": _sunburst,
        "params": {"rays": _i(18, 8, 48), "inner_frac": _f(0.16, 0.05, 0.4)},
    },
    "hex_field": {
        "fn": _hex_field,
        "params": {"size": _f(26.0, 12.0, 64.0)},
    },
    "flower_bloom": {
        "fn": _flower_bloom,
        "params": {
            "petals": _i(8, 5, 14),
            "bloom_frac": _f(0.30, 0.10, 0.5),
            "cx_frac": _f(0.5, 0.15, 0.85),
            "cy_frac": _f(0.42, 0.15, 0.8),
            "stem": _b(True),
        },
    },
}

#: Background-class primitives আগে বসে (recipe order ঠিক রাখতে director-এ)।
BACKGROUND_PRIMITIVES: frozenset[str] = frozenset(
    {
        "sunset_scene",
        "mesh_gradient",
        "noise_cloud",
        "grid_flux",
        "aurora_band",
        "wave_field",
        "contour_lines",
        "hex_field",
        "particle_constellation",
    }
)

PRIMITIVE_NAMES: tuple[str, ...] = tuple(PRIMITIVES)


def render_primitive(
    name: str,
    width: int,
    height: int,
    palette: tuple[str, ...],
    seed: int,
    params: dict[str, Any],
    uid: str,
) -> str:
    """একটা primitive → SVG fragment (validation পরে ডাকা হয়, তাই সরাসরি call)।"""
    generator: Callable[..., str] = PRIMITIVES[name]["fn"]
    return generator(width, height, palette, seed, params, uid)
