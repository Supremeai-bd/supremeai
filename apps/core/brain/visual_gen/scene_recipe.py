"""SceneRecipe — ছোট AI-র জন্য strict JSON contract (code-to-image, issue #7).

Recipe হলো "শেখার টার্গেট": tiny model (1B–7B / LoRA / few-shot) শুধু এই
schema মেনে JSON দেবে, কোনো free-form কোড নয়। Validation কঠোর (unknown key
reject) — কারণ hallucinated params চুপচাপ মানা নেওয়া হয় না, error দেওয়া হয়
(তাই tiny model ভুল থেকে শেখে)।

শুধু stdlib — কোনো বাইরের dependency নেই (bridge doctrine)।
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .primitives import PRIMITIVES, resolve_palette

SCHEMA_VERSION = 1
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

#: Canvas সীমা — 4K পর্যন্ত, তার বেশি কোনো "tiny" render নয়।
MIN_SIZE, MAX_SIZE = 64, 4096
MAX_LAYERS = 12
MAX_PALETTE = 8
MAX_TITLE = 80


class RecipeError(ValueError):
    """Recipe validation failure — message-এ প্রতিটি path ও কারণ থাকে।"""

    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        super().__init__("invalid scene recipe: " + "; ".join(self.errors))


@dataclass(frozen=True)
class Canvas:
    width: int = 1280
    height: int = 720
    background: str = "#0A100E"


@dataclass(frozen=True)
class Layer:
    primitive: str
    params: dict[str, Any] = field(default_factory=dict)
    opacity: float = 1.0


@dataclass(frozen=True)
class SceneRecipe:
    version: int
    canvas: Canvas
    palette: tuple[str, ...]
    layers: tuple[Layer, ...]
    seed: int
    title: str = ""

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable form (LLM few-shot examples এটা দেখে শেখে)।"""
        return {
            "version": self.version,
            "canvas": {
                "width": self.canvas.width,
                "height": self.canvas.height,
                "background": self.canvas.background,
            },
            "palette": list(self.palette),
            "layers": [
                {"primitive": ly.primitive, "params": dict(ly.params), "opacity": ly.opacity}
                for ly in self.layers
            ],
            "seed": self.seed,
            "title": self.title,
        }


def _check_hex(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, str) or not HEX_RE.match(value):
        errors.append(f"{path}: expected '#RRGGBB' hex color, got {value!r}")


def _check_value(value: Any, path: str, errors: list[str], spec: dict[str, Any]) -> None:
    kind = spec.get("type")
    if kind == "str":
        if not isinstance(value, str):
            errors.append(f"{path}: expected str, got {value!r}")
        elif "max_len" in spec and len(value) > spec["max_len"]:
            errors.append(f"{path}: longer than {spec['max_len']} chars")
        return
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            errors.append(f"{path}: expected int, got {value!r}")
            return
    elif kind == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append(f"{path}: expected number, got {value!r}")
            return
    elif kind == "bool":
        if not isinstance(value, bool):
            errors.append(f"{path}: expected bool, got {value!r}")
            return
    else:  # pragma: no cover - spec authoring bug
        errors.append(f"{path}: unknown param type {kind!r}")
        return

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "min" in spec and value < spec["min"]:
            errors.append(f"{path}: {value} < min {spec['min']}")
        if "max" in spec and value > spec["max"]:
            errors.append(f"{path}: {value} > max {spec['max']}")
    if kind == "float" and isinstance(value, int) and not isinstance(value, bool):
        pass  # int is an acceptable float


def validate_layer(data: Any, path: str, errors: list[str]) -> Layer | None:
    if not isinstance(data, dict):
        errors.append(f"{path}: expected object, got {type(data).__name__}")
        return None

    allowed = {"primitive", "params", "opacity"}
    unknown = sorted(set(data) - allowed)
    if unknown:
        errors.append(f"{path}: unknown keys {unknown}")

    primitive = data.get("primitive")
    if not isinstance(primitive, str) or primitive not in PRIMITIVES:
        errors.append(
            f"{path}.primitive: unknown primitive {primitive!r} "
            f"(choose from {sorted(PRIMITIVES)})"
        )
        return None

    spec = PRIMITIVES[primitive]["params"]
    raw_params = data.get("params", {})
    if not isinstance(raw_params, dict):
        errors.append(f"{path}.params: expected object, got {type(raw_params).__name__}")
        raw_params = {}

    params: dict[str, Any] = {}
    for key, value in raw_params.items():
        if key not in spec:
            errors.append(
                f"{path}.params.{key}: unknown param for {primitive!r} "
                f"(allowed: {sorted(spec)})"
            )
            continue
        _check_value(value, f"{path}.params.{key}", errors, spec[key])
        params[key] = value
    # Defaults fill (tiny model যেন সব key মনে রাখতে না বাধ্য হয়)।
    for key, pspec in spec.items():
        if key not in params and "default" in pspec:
            params[key] = pspec["default"]

    opacity = data.get("opacity", 1.0)
    if isinstance(opacity, bool) or not isinstance(opacity, (int, float)):
        errors.append(f"{path}.opacity: expected number, got {opacity!r}")
        opacity = 1.0
    elif not 0.0 <= float(opacity) <= 1.0:
        errors.append(f"{path}.opacity: {opacity} outside [0, 1]")
        opacity = 1.0

    return Layer(primitive=primitive, params=params, opacity=float(opacity))


def validate_recipe(data: Any) -> SceneRecipe:
    """JSON dict → ``SceneRecipe``; সমস্যা হলে সব error একসাথে ``RecipeError``।"""
    errors: list[str] = []
    if not isinstance(data, dict):
        raise RecipeError([f"root: expected object, got {type(data).__name__}"])

    allowed = {"version", "canvas", "palette", "layers", "seed", "title"}
    unknown = sorted(set(data) - allowed)
    if unknown:
        errors.append(f"root: unknown keys {unknown}")

    version = data.get("version")
    if version != SCHEMA_VERSION:
        errors.append(f"version: expected {SCHEMA_VERSION}, got {version!r}")

    canvas_raw = data.get("canvas", {})
    if not isinstance(canvas_raw, dict):
        errors.append("canvas: expected object")
        canvas_raw = {}
    width = canvas_raw.get("width", 1280)
    height = canvas_raw.get("height", 720)
    background = canvas_raw.get("background", "#0A100E")
    for name, value in (("width", width), ("height", height)):
        if isinstance(value, bool) or not isinstance(value, int):
            errors.append(f"canvas.{name}: expected int, got {value!r}")
        elif not MIN_SIZE <= value <= MAX_SIZE:
            errors.append(
                f"canvas.{name}: {value} outside [{MIN_SIZE}, {MAX_SIZE}]"
            )
    _check_hex(background, "canvas.background", errors)

    palette_raw = data.get("palette")
    palette: tuple[str, ...] = ()
    if isinstance(palette_raw, str):
        # নাম-ভিত্তিক palette চলবে ("sovereign") — director এভাবেই পাঠায়।
        try:
            palette = resolve_palette(palette_raw)
        except KeyError:
            errors.append(f"palette: unknown palette name {palette_raw!r}")
    elif isinstance(palette_raw, list):
        if not 1 <= len(palette_raw) <= MAX_PALETTE:
            errors.append(f"palette: expected 1..{MAX_PALETTE} colors")
        for i, color in enumerate(palette_raw):
            _check_hex(color, f"palette[{i}]", errors)
        palette = tuple(c for c in palette_raw if isinstance(c, str) and HEX_RE.match(c))
        if not palette and not errors:
            errors.append("palette: no valid colors")
    else:
        errors.append("palette: expected list of hex colors or a palette name")

    layers_raw = data.get("layers")
    layers: list[Layer] = []
    if not isinstance(layers_raw, list) or not layers_raw:
        errors.append("layers: expected non-empty list")
    elif len(layers_raw) > MAX_LAYERS:
        errors.append(f"layers: {len(layers_raw)} > max {MAX_LAYERS}")
    else:
        for i, layer_raw in enumerate(layers_raw):
            layer = validate_layer(layer_raw, f"layers[{i}]", errors)
            if layer is not None:
                layers.append(layer)

    seed = data.get("seed", 0)
    if isinstance(seed, bool) or not isinstance(seed, int):
        errors.append(f"seed: expected int, got {seed!r}")
        seed = 0
    elif seed < 0 or seed > 2**31 - 1:
        errors.append(f"seed: {seed} outside [0, 2**31-1]")

    title = data.get("title", "")
    if not isinstance(title, str):
        errors.append(f"title: expected str, got {title!r}")
        title = ""
    elif len(title) > MAX_TITLE:
        errors.append(f"title: longer than {MAX_TITLE} chars")

    if errors:
        raise RecipeError(errors)

    return SceneRecipe(
        version=SCHEMA_VERSION,
        canvas=Canvas(width=int(width), height=int(height), background=background),
        palette=palette,
        layers=tuple(layers),
        seed=int(seed),
        title=title,
    )
