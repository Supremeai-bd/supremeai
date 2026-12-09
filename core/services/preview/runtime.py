"""ব্রাউজার-রানটাইম: একটি ছোট CommonJS-স্টাইল লোডার (Vite-এর মতো लिंकিং)।

বাংলা: বিল্ডের সময়েই N মডিউল ``__def(id, factory)``-এ মোড়া হয়; ব্রাউজারে
``__req(entry)`` শুধু লেজি-অ্যাবেল করলেই চালায়। React/ReactDOM UMD গ্লোবাল থেকে,
বাকি প্যাকেজ import-map দিয়ে। CSS ইমপোর্ট stub — ভুয়া "module not available" নয়।

আলাদা মডিউল রাখার কারণ: প্রিলিউড (ব্রাউজারে চলা JS) ও পাইথন-লজিক আলাদা রাখলে
ফাইল-বাজেটও মানা যায়, আর রানটাইম পড়া/বদলানো নিরাপদ হয়।
"""

from __future__ import annotations

import html
import json

from core.services.preview.limits import PreviewFile
from core.services.preview.paths import _is_css
from core.services.preview.resolve import (
    _as_text,
    _extract_imports,
    _join_relative,
    _resolve_module,
    _strip_query,
)

__all__ = ["_RUNTIME_PRELUDE", "_module_link_code"]


_RUNTIME_PRELUDE = """/* SupremeAI Live Preview runtime — N modules → one IIFE (Vite-like linking) */
var __modules = Object.create(null);
var __cache = Object.create(null);
function __def(id, factory) { __modules[id] = factory; }
function __resolve(fromId, spec) {
  if (spec.charAt(0) !== '.') return spec;
  var base = fromId.split('/').slice(0, -1);
  var parts = spec.split('/');
  for (var i = 0; i < parts.length; i++) {
    var p = parts[i];
    if (p === '' || p === '.') continue;
    if (p === '..') base.pop(); else base.push(p);
  }
  return base.join('/');
}
function __find(id) {
  if (__modules[id]) return id;
  var exts = ['.tsx', '.jsx', '.ts', '.js', '.mjs', '.css'];
  for (var i = 0; i < exts.length; i++) if (__modules[id + exts[i]]) return id + exts[i];
  for (var j = 0; j < exts.length; j++) if (__modules[id + '/index' + exts[j]]) return id + '/index' + exts[j];
  return null;
}
var __extCache = Object.create(null);
function __ext(name) {
  if (__extCache[name]) return __extCache[name];
  if (name === 'react') return window.React;
  if (name === 'react-dom' || name === 'react-dom/client') return window.ReactDOM;
  if (name === 'react/jsx-runtime' || name === 'react/jsx-dev-runtime') {
    if (window.React) {
      window.ReactJSXRuntime = window.ReactJSXRuntime || {
        Fragment: window.React.Fragment,
        jsx: function (t, p, k) { p = p || {}; if (k !== undefined) p.key = k; return window.React.createElement(t, p); },
        jsxs: function (t, p, k) { p = p || {}; if (k !== undefined) p.key = k; return window.React.createElement(t, p); }
      };
      return window.ReactJSXRuntime;
    }
  }
  return undefined;
}
function __req(rawId) {
  var id = __find(rawId);
  if (!id) {
    var e = __ext(rawId);
    if (e) return e;
    console.warn('[preview] module not available:', rawId, '— using an empty stub');
    return {};
  }
  if (__cache[id]) return __cache[id].exports;
  var mod = { exports: {} };
  __cache[id] = mod;
  __modules[id](mod, mod.exports, function (spec) { return __req(__resolve(id, spec)); });
  return mod.exports;
}
"""

_IMPORT_COUNTER = [0]




def _module_link_code(
    entry: str, files: dict[str, PreviewFile]
) -> tuple[str, str, list[str]]:
    """DFS-order-এ প্রতিটি মডিউল CommonJS-স্টাইলে র্যাপ করে এক IIFE বানাই।

    returns ``(js, imported_css, warnings)``।

    বাংলা: ``_RESIDUAL_JSX`` build-এর সময় ট্র্যাক করে — প্রিকম্পাইল না হওয়া
    (Babel-নির্ভর) ফাইল থাকলে তবেই ব্রাউজারে Babel স্ক্রিপ্ট যোগ হয়।
    """
    # বাংলা: ``_RESIDUAL_JSX`` :mod:`.linking`-এ থাকে — মডিউল-স্কোপে আনলে
    # সাইক্লিক-ইমপোর্ট (linking → runtime; runtime → linking), তাই lazy।
    from core.services.preview import linking as _linking

    _linking._RESIDUAL_JSX.clear()
    from core.services.preview.linking import (
        _link_module,
        _residual_jsx,
        _transform_module,
    )

    order: list[str] = []
    state: dict[str, int] = {}
    warnings: list[str] = []
    css_imports: list[str] = []

    def visit(path: str) -> None:
        if state.get(path):
            return
        state[path] = 1
        f = files.get(path)
        if f is None:
            return
        if _is_css(path):
            css_imports.append(_as_text(f))
            state[path] = 2
            return
        text = _transform_module(_as_text(f), path)
        for spec in _extract_imports(text):
            if not spec.startswith((".", "/")):
                continue
            resolved = _resolve_module(
                _join_relative(path, _strip_query(spec)), files
            ) or _resolve_module(_strip_query(spec), files)
            if resolved:
                visit(resolved)
            else:
                warnings.append(f"Missing import '{spec}' in {path}")
        state[path] = 2
        order.append(path)

    visit(entry)

    parts: list[str] = [_RUNTIME_PRELUDE]
    for path in order:
        f = files[path]
        if _is_css(path):
            # CSS ইনলাইন হয়ে গেছে — import-টি যেন ভাঙা মডিউল-ওয়ার্নিং না দেয়
            parts.append(f'__def({json.dumps(path)}, function () {{ return {{}}; }});')
            continue
        raw = _as_text(f)
        code = _link_module(_transform_module(raw, path))
        if _residual_jsx(code, raw):
            _linking._RESIDUAL_JSX.append(path)
        parts.append(
            f"/* ══ {path} ══ */\n"
            f"__def({json.dumps(path)}, function (module, exports, require) {{\n"
            f"const __m = module, __e = exports, __r = require;\n"
            f"{code}\n"
            f"}});"
        )
    # CSS ফাইলগুলো JS থেকে import হলেও (side-effect) stub-registry-তে থাকুক —
    # নাহলে ব্রাউজার-কনসোলে ভুয়া "module not available" সতর্কবার্তা ওঠে।
    for path in files:
        if _is_css(path) and f'__def({json.dumps(path)}' not in "\n".join(parts):
            parts.append(f'__def({json.dumps(path)}, function () {{ return {{}}; }});')
    parts.append(f"__req({json.dumps(entry)});")
    return "\n\n".join(parts), "\n\n".join(css_imports), warnings


