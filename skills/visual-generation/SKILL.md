---
name: visual-generation
version: 0.1.0
description: Convert any user image/visual requirement into a zero-cost JSON Scene Recipe (code-to-image via the Tiny AI Brain) and render it as SVG/HTML/PNG — no paid image APIs.
triggers: [image generation, create an image, banner design, wallpaper, poster, gradient background, ছবি বানাও, নকশা ডিজাইন, পোস্টার বানাও, ওয়ালপেপার]
permission_level: read
memory_policy: write
owner: supremeai-skills
verification_required: true
evidence_requirements: [validated recipe JSON, rendered SVG/HTML, pixel non-empty check for raster output]
idempotency: one recipe per requirement + seed
stop_conditions: [photorealistic human/animal request, invalid recipe after fallback]
---

# Visual Generation (Zero-Cost Code-to-Image)

## Purpose
ইউজারের যেকোনো ছবির/ভিজ্যুয়াল requirement পড়ে **JSON Scene Recipe** তৈরি করা এবং
সেটাকে SVG/HTML (live) বা PNG (headless) ছবিতে রেন্ডার করা — কোনো paid image
API (DALL-E / Imagen / Midjourney) ছাড়াই। এটা "পিক্সেল আঁকা" নয়, **কোড লেখা**।

> যাচাই: 2026-12-20 · idea ledger issue #7 (Zero-Cost Procedural / Code-to-Image
> Generation via Tiny AI Brain) · anchor `core/brain/cognitive_router.py`,
> `core/brain/economic_optimizer.py`, `core/brain/model_registry.py`।

## Rule (non-negotiable)
1. **শুধু recipe, শুধু catalog:** প্রতিটা output হবে একটা valid JSON Scene Recipe।
   নিজে থেকে SVG/HTML/CSS হাতে লিখবে না — শুধু catalog-এর primitive ও param বেছে নেবে।
2. **কোনো paid image API নেই:** খরচ সবসময় $0.00
   (`economic_optimizer.procedural_visual_decision()`)।
3. **সৎ সীমাবদ্ধতা:** photorealistic human / animal / food / real photo চাইলে
   অস্বীকার নয় — abstract geometry-তে map করবে (orb, gradient, particles, rings)
   এবং সীমাবদ্ধতাটা এক লাইনে বলে দেবে।
4. **Deterministic:** একই requirement + একই seed → একই output (CRC32 seed)।
5. **Strict validation:** unknown key/primitive/param চুপচাপ মানা হয় না —
   `RecipeError` দেখাও, তারপর fallback recipe দাও।

## Procedure
1. **Read** the requirement — subject, mood/color, size/use (poster/story/banner/
   wallpaper/chart/diagram), text-to-show (≤40 chars)। বাংলা বা English — দুটোই চলবে।
2. **Choose 1–3 primitives** (background আগে, foreground পরে):
   | Requirement ভাব | Primitive |
   |---|---|
   | গোলক/-crystal/orb/gem | `crystalline_orb` |
   | কক্ষপথ/ring/orbit | `orbital_rings` |
   | তারা/network/particles | `particle_constellation` |
   | অরোরা/sky ribbons | `aurora_band` |
   | নরম gradient backdrop | `mesh_gradient` |
   | ব্যানার/কার্ড/glass label | `glass_banner` |
   | তরঙ্গ/ocean/sound | `wave_field` |
   | tech grid/circuit bg | `grid_flux` |
   | topographic map lines | `contour_lines` |
   | cloud/fog/smoke texture | `noise_cloud` |
   | chart/statistics | `data_bars` |
   | flow/architecture diagram | `flow_diagram` |
   | sun rays/emblem burst | `sunburst` |
   | honeycomb/hex pattern | `hex_field` |
3. **Palette** (mood → name): green/brand → `sovereign`; blue/ocean → `ocean`;
   warm/sunset → `sunset`; purple/colorful → `aurora`/`violet`; minimal B/W → `mono`।
   Default: `sovereign`।
4. **Canvas:** default 1280×720; square → 1080×1080; story/portrait → 1080×1920;
   wallpaper/wide → 1920×1080; 4K → 3840×2160। background গাঢ় থাকবে
   (light mood ছাড়া)।
5. **Emit JSON** exactly per schema (see `build_director_prompt` few-shot):
   `version, canvas, palette, layers[{primitive, params, opacity}], seed, title`।
6. **Verify:**
   - `validate_recipe(json)` → কোনো error নেই;
   - `render_svg(recipe)` well-formed XML; `render_html(recipe)` standalone;
   - raster হলে `render_png` + `png_has_visible_pixels(png) is True`
     (backend না থাকলে `RasterBackendUnavailable` — সৎ error, ফাঁকা ছবি নয়);
   - router: `SUPREMEAI_VISUAL_GEN=1` চালু থাকলে `CognitiveRouter.route`
     ছবি-requirement `procedural_visual` lane-এ পাঠায় (default ON = free-first policy 2026-12-21; `SUPREMEAI_VISUAL_GEN=0` = rollback)।

## Existing implementation
- `core/brain/visual_gen/primitives.py` — ১৪টা SVG primitive + palettes + param specs।
- `core/brain/visual_gen/scene_recipe.py` — strict JSON contract (`validate_recipe`)।
- `core/brain/visual_gen/director.py` — rule director (EN+বাংলা), few-shot
  `build_director_prompt`, LLM adapter `direct_with_llm`, router payload
  `build_visual_route`।
- `core/brain/visual_gen/render.py` — SVG/HTML + Playwright PNG backend
  (declared dep, নতুন manifest ছাড়া), stdlib PNG pixel assertion।
- Wiring: `core/brain/cognitive_router.py` (flag `SUPREMEAI_VISUAL_GEN`),
  `core/brain/economic_optimizer.py` (`procedural_visual_decision`, $0.00)।
- Tests: `tests/test_visual_gen.py`।

## Stop conditions
- Requirement শুধু photorealistic ফটোগ্রাফি (মানুষ/প্রাণী/খাবারের বাস্তব ছবি) —
  abstract fallback দিয়েও মিলছে না বলে সৎভাবে জানাও।
- পরপর দুবার invalid recipe (LLM + fallback দুটোই) — থেমে সেই error দেখাও।
