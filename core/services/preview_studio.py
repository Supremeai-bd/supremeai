"""Preview Studio — the mini-IDE page served next to every live preview.

বাংলা মন্তব্য
==============
প্রিভিউ শুধু "দেখা" নয় — টেক্সট-বক্সে কোড বদলালে সাথে সাথে (debounce 600ms)
``POST /api/v1/preview`` দিয়ে নতুন বিল্ড হয় এবং iframe reload হয়। ফলে ইউজার
AI-এর কোড *চালিয়ে* দেখতে পারে, বদলে দেখতে পারে — ঠিক যেমন Claude artifacts /
v0-এ হয়।

এই পেজটি:
* একই capability token-এ চলে (``/api/v1/preview/p/{id}/studio``) — আলাদা auth নেই;
* iframe-টি ``sandbox="allow-scripts allow-forms allow-popups allow-modals"``
  (``allow-same-origin`` নেই) — ইউজার-কোড মূল অ্যাপের origin-এ পৌঁছাতে পারে না;
* ফাইল-ট্যাব, লাইন-সংখ্যা, Ctrl/Cmd+S, reset, zip-download, new-tab সব আছে।

Zero-build: কোনো ফ্রেমওয়ার্ক/স্টাইলশিট-File নেই — একটি self-contained HTML।
"""

from __future__ import annotations

import html
import json
import re
from typing import Any

_CSP = (
    "sandbox allow-scripts allow-forms allow-popups allow-modals allow-downloads; "
    "default-src 'none'; "
    "style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline'; "
    "img-src data: https:; "
    "font-src data:; "
    "connect-src 'self'; "
    "frame-src 'self'; "
    "form-action 'none'; "
    "base-uri 'none'"
)


def studio_headers() -> dict[str, str]:
    return {
        "Content-Security-Policy": _CSP,
        "X-Frame-Options": "SAMEORIGIN",
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Robots-Tag": "noindex, nofollow",
    }


_EXT_LANG = {
    ".tsx": "tsx",
    ".ts": "ts",
    ".jsx": "jsx",
    ".js": "js",
    ".mjs": "js",
    ".css": "css",
    ".html": "html",
}


def _lang(path: str) -> str:
    for ext, name in _EXT_LANG.items():
        if path.endswith(ext):
            return name
    return "text"


def _readonly(path: str) -> bool:
    return not any(path.endswith(ext) for ext in _EXT_LANG)


def render_studio_page(entry: Any) -> str:
    """Build the mini-IDE HTML for one stored preview entry."""
    preview_id = html.escape(str(entry.preview_id))
    title = html.escape(str(entry.title or "Live Preview"))
    sources: dict[str, str] = dict(getattr(entry, "sources", {}) or {})
    files_list: list[str] = [p for p in getattr(entry, "files", []) if p in sources] or list(sources)
    warnings: list[str] = list(getattr(entry, "warnings", []) or [])
    deps: list[str] = list(getattr(entry, "external_deps", []) or [])

    initial = files_list[0] if files_list else ""
    payload = json.dumps(
        {
            "previewId": str(entry.preview_id),
            "title": str(entry.title or "Live Preview"),
            "files": files_list,
            "contents": {p: sources[p] for p in files_list},
            "readonly": {p: _readonly(p) for p in files_list},
            "langs": {p: _lang(p) for p in files_list},
            "warnings": warnings,
            "externalDeps": deps,
            "initial": initial,
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")

    return _STUDIO_TEMPLATE.replace("__TITLE__", title).replace(
        "__PREVIEW_ID__", preview_id
    ).replace("__BOOTSTRAP__", payload)


_STUDIO_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>__TITLE__ · Live Preview Studio</title>
<style>
  :root {
    color-scheme: dark;
    --bg: #0b0f17; --panel: #111827; --panel-2: #0f1523; --line: #ffffff14;
    --text: #e5e7eb; --muted: #94a3b8; --brand: #6366f1; --brand-2: #22d3ee;
    --ok: #34d399; --warn: #fbbf24; --err: #f87171;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
    --sans: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  }
  * { box-sizing: border-box; }
  html, body { height: 100%; }
  body {
    margin: 0; font-family: var(--sans); color: var(--text);
    background: radial-gradient(1200px 600px at 20% -10%, #1e1b4b55, transparent 60%),
                radial-gradient(900px 500px at 110% 10%, #0e7490 33, transparent 60%),
                var(--bg);
    display: grid; grid-template-rows: auto 1fr; overflow: hidden;
  }
  header {
    display: flex; align-items: center; gap: 12px; padding: 10px 14px;
    border-bottom: 1px solid var(--line); background: #0b0f17cc; backdrop-filter: blur(8px);
  }
  .brand { display: flex; align-items: center; gap: 9px; font-weight: 650; letter-spacing: -0.01em; }
  .logo {
    width: 22px; height: 22px; border-radius: 7px;
    background: linear-gradient(135deg, var(--brand), var(--brand-2));
    box-shadow: 0 0 24px #6366f155;
  }
  .title { font-size: 13px; color: var(--muted); font-weight: 500; overflow: hidden;
    text-overflow: ellipsis; white-space: nowrap; max-width: 34vw; }
  .spacer { flex: 1; }
  .pill {
    font-size: 11px; padding: 3px 9px; border-radius: 999px; border: 1px solid var(--line);
    color: var(--muted); display: inline-flex; align-items: center; gap: 6px; white-space: nowrap;
  }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--ok); box-shadow: 0 0 8px var(--ok); }
  .dot.busy { background: var(--warn); box-shadow: 0 0 8px var(--warn); }
  .dot.err { background: var(--err); box-shadow: 0 0 8px var(--err); }
  button, a.btn {
    font: inherit; font-size: 12.5px; color: var(--text); background: #ffffff0d;
    border: 1px solid var(--line); border-radius: 8px; padding: 6px 11px; cursor: pointer;
    text-decoration: none; display: inline-flex; align-items: center; gap: 6px;
    transition: background .15s ease, transform .1s ease, border-color .15s ease;
  }
  button:hover, a.btn:hover { background: #ffffff1a; border-color: #ffffff2b; }
  button:active { transform: translateY(1px); }
  button.primary {
    background: linear-gradient(135deg, var(--brand), #4f46e5); border-color: #6366f155; font-weight: 600;
  }
  button.primary:hover { filter: brightness(1.08); }
  button:disabled { opacity: .5; cursor: not-allowed; }

  main {
    display: grid; grid-template-columns: minmax(220px, 260px) minmax(0, 1fr) minmax(0, 1.1fr);
    min-height: 0;
  }
  .panel { min-height: 0; display: flex; flex-direction: column; background: var(--panel);
    border-right: 1px solid var(--line); }
  .panel:last-child { border-right: 0; }
  .panel-head {
    display: flex; align-items: center; gap: 8px; padding: 9px 12px; font-size: 11.5px;
    letter-spacing: .06em; text-transform: uppercase; color: var(--muted);
    border-bottom: 1px solid var(--line); background: var(--panel-2);
  }
  .panel-head .spacer { flex: 1; }
  .files { overflow: auto; padding: 6px; }
  .file {
    display: flex; align-items: center; gap: 8px; width: 100%; text-align: left;
    background: transparent; border: 1px solid transparent; border-radius: 7px;
    padding: 6px 8px; font-family: var(--mono); font-size: 12px; color: var(--muted); cursor: pointer;
  }
  .file:hover { background: #ffffff0d; color: var(--text); }
  .file.active { background: #6366f11f; border-color: #6366f140; color: #c7d2fe; }
  .file .ext {
    font-size: 9px; text-transform: uppercase; padding: 1px 5px; border-radius: 4px;
    background: #ffffff12; color: var(--muted); letter-spacing: .04em;
  }
  .file.active .ext { background: #6366f133; color: #c7d2fe; }
  .file-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .meta { margin-top: auto; padding: 10px 12px; font-size: 11px; color: #64748b;
    border-top: 1px solid var(--line); line-height: 1.6; }

  .editor-wrap { display: flex; min-height: 0; flex: 1; position: relative; background: #0a0e16; }
  .gutter {
    font-family: var(--mono); font-size: 12.5px; line-height: 1.62; color: #3f4a5f;
    padding: 12px 8px 12px 12px; text-align: right; user-select: none; overflow: hidden;
    background: #0a0e16; border-right: 1px solid #ffffff0a; min-width: 44px;
  }
  textarea {
    flex: 1; width: 100%; resize: none; border: 0; outline: none; background: transparent;
    color: #dbe4ff; font-family: var(--mono); font-size: 12.5px; line-height: 1.62;
    padding: 12px 14px; tab-size: 2; white-space: pre; overflow: auto; caret-color: var(--brand-2);
  }
  textarea[readonly] { color: #8b95a8; }
  .banner {
    display: none; gap: 8px; align-items: flex-start; padding: 9px 12px; font-size: 12px;
    background: #1f1013; color: #fca5a5; border-bottom: 1px solid #7f1d1d44; white-space: pre-wrap;
    font-family: var(--mono); max-height: 30%; overflow: auto;
  }
  .banner.show { display: flex; }
  .banner b { color: #fda4af; }
  .preview-panel { background: #0f1523; }
  iframe { flex: 1; width: 100%; border: 0; background: #fff; min-height: 0; }
  .warnbar {
    font-size: 11.5px; color: var(--warn); padding: 7px 12px; border-bottom: 1px solid var(--line);
    background: #fbbf240f; display: none;
  }
  .warnbar.show { display: block; }
  .kbd { font-family: var(--mono); font-size: 10.5px; background: #ffffff12; border-radius: 4px;
    padding: 1px 5px; border: 1px solid var(--line); }
  @media (max-width: 900px) {
    main { grid-template-columns: 1fr; grid-template-rows: minmax(0, 0.9fr) minmax(0, 1.1fr); }
    .panel.files-panel { display: none; }
    .title { max-width: 40vw; }
  }
  .toast {
    position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%) translateY(20px);
    background: #111827ee; border: 1px solid var(--line); color: var(--text); font-size: 12.5px;
    padding: 8px 14px; border-radius: 10px; opacity: 0; pointer-events: none;
    transition: opacity .18s ease, transform .18s ease; box-shadow: 0 10px 30px #0008;
  }
  .toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }
</style>
</head>
<body>
<header>
  <div class="brand"><div class="logo"></div>Live Preview</div>
  <div class="title" id="doc-title">__TITLE__</div>
  <div class="spacer"></div>
  <span class="pill"><span class="dot" id="status-dot"></span><span id="status-text">ready</span></span>
  <button id="btn-rebuild" class="primary" title="Rebuild from the current files (Ctrl/Cmd+S)">▶ Run</button>
  <button id="btn-reset" title="Discard local edits and reload the original files">↺ Reset</button>
  <a class="btn" id="btn-open" href="#" target="_blank" rel="noopener" title="Open the preview in a new tab">↗ Open</a>
  <a class="btn" id="btn-zip" href="#" title="Download the built page as a zip">⤓ .zip</a>
</header>
<main>
  <section class="panel files-panel">
    <div class="panel-head">Files <span class="spacer"></span><span id="file-count"></span></div>
    <div class="files" id="file-list"></div>
    <div class="meta" id="meta"></div>
  </section>
  <section class="panel">
    <div class="panel-head">
      <span id="editor-name">—</span><span class="spacer"></span>
      <span class="pill" style="border:none;background:none;padding:0;color:#64748b"><span class="kbd">⌘/Ctrl</span>+<span class="kbd">S</span> run</span>
    </div>
    <div class="warnbar" id="warnbar"></div>
    <div class="editor-wrap">
      <div class="gutter" id="gutter">1</div>
      <textarea id="editor" spellcheck="false" autocomplete="off" autocapitalize="off" wrap="off"></textarea>
    </div>
    <div class="banner" id="banner"></div>
  </section>
  <section class="panel preview-panel">
    <div class="panel-head">Preview <span class="spacer"></span><span id="preview-meta"></span></div>
    <iframe id="preview" title="Live preview" sandbox="allow-scripts allow-forms allow-popups allow-modals allow-downloads"></iframe>
  </section>
</main>
<div class="toast" id="toast"></div>
<script>
(function () {
  "use strict";
  var BOOT = __BOOTSTRAP__;
  var $ = function (id) { return document.getElementById(id); };
  var editor = $("editor"), gutter = $("gutter"), fileList = $("file-list"), frame = $("preview");
  var banner = $("banner"), statusDot = $("status-dot"), statusText = $("status-text");
  var toastEl = $("toast");

  var state = {
    files: BOOT.files.slice(),
    contents: Object.assign({}, BOOT.contents),
    original: Object.assign({}, BOOT.contents),
    readonly: Object.assign({}, BOOT.readonly),
    langs: Object.assign({}, BOOT.langs),
    active: BOOT.initial || BOOT.files[0] || null,
    previewUrl: "/api/v1/preview/p/" + encodeURIComponent(BOOT.previewId),
    timer: null,
    dirty: false,
    building: false,
    lastOkUrl: "/api/v1/preview/p/" + encodeURIComponent(BOOT.previewId)
  };

  function toast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { toastEl.classList.remove("show"); }, 1800);
  }
  function setStatus(kind, text) {
    statusDot.className = "dot" + (kind === "busy" ? " busy" : kind === "err" ? " err" : "");
    statusText.textContent = text;
  }
  function showBanner(kind, title, detail) {
    if (!kind) { banner.classList.remove("show"); banner.textContent = ""; return; }
    banner.classList.add("show");
    banner.innerHTML = "";
    var strong = document.createElement("b");
    strong.textContent = title;
    banner.appendChild(strong);
    var span = document.createElement("div");
    span.style.flex = "1";
    span.textContent = detail;
    banner.appendChild(span);
  }

  function renderFiles() {
    fileList.innerHTML = "";
    state.files.forEach(function (path) {
      var btn = document.createElement("button");
      btn.className = "file" + (path === state.active ? " active" : "");
      btn.dataset.path = path;
      var ext = document.createElement("span");
      ext.className = "ext";
      ext.textContent = (state.langs[path] || "file").slice(0, 4);
      var name = document.createElement("span");
      name.className = "file-name";
      name.textContent = path;
      btn.appendChild(ext);
      btn.appendChild(name);
      btn.addEventListener("click", function () { selectFile(path); });
      fileList.appendChild(btn);
    });
    $("file-count").textContent = state.files.length + " file" + (state.files.length === 1 ? "" : "s");
  }

  function selectFile(path) {
    state.active = path;
    var ro = !!state.readonly[path];
    editor.value = state.contents[path] != null ? state.contents[path] : "";
    editor.readOnly = ro;
    $("editor-name").textContent = path;
    renderFiles();
    updateGutter();
    editor.scrollTop = 0;
  }

  function updateGutter() {
    var lines = editor.value.split("\n").length;
    var out = [];
    for (var i = 1; i <= Math.max(lines, 1); i++) out.push(i);
    gutter.textContent = out.join("\n");
    gutter.scrollTop = editor.scrollTop;
  }

  function metaLine() {
    var total = 0;
    state.files.forEach(function (p) { total += (state.contents[p] || "").length; });
    var deps = BOOT.externalDeps.length ? " · deps: " + BOOT.externalDeps.join(", ") : "";
    $("meta").textContent = state.files.length + " files · " + total.toLocaleString() + " chars" + deps;
  }

  function build(files, opts) {
    opts = opts || {};
    if (state.building) return;
    state.building = true;
    setStatus("busy", "building…");
    $("btn-rebuild").disabled = true;
    // capability-token rebuild: same token, new build (studio needs no Bearer)
    fetch("/api/v1/preview/p/" + encodeURIComponent(BOOT.previewId) + "/rebuild", {
      method: "POST",
      credentials: "omit",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: BOOT.title, files: files })
    }).then(function (res) {
      return res.json().then(function (body) { return { ok: res.ok, body: body }; });
    }).then(function (r) {
      if (!r.ok) {
        var detail = (r.body && (r.body.detail || r.body.error)) || "Build failed.";
        if (typeof detail !== "string") detail = JSON.stringify(detail);
        showBanner("err", "Build error", detail);
        setStatus("err", "build failed");
        return;
      }
      showBanner(null);
      state.previewUrl = r.body.url || ("/api/v1/preview/p/" + encodeURIComponent(r.body.preview_id));
      state.lastOkUrl = state.previewUrl;
      frame.src = state.previewUrl + "?t=" + Date.now();
      $("meta").textContent = r.body.files.length + " files · " +
        (r.body.bytes || 0).toLocaleString() + " bytes built" +
        (r.body.external_deps && r.body.external_deps.length ? " · " + r.body.external_deps.join(", ") : "");
      $("btn-open").href = state.previewUrl;
      $("btn-zip").href = (r.body.download_url || state.previewUrl.replace(/\/p\/([^/]+)$/, "/p/$1/download.zip"));
      setStatus("ok", "live · " + Math.round((r.body.bytes || 0) / 1024) + " KB");
      if (opts.toast !== false) toast("Rebuilt in " + (opts.elapsed || 0) + " ms");
    }).catch(function (err) {
      showBanner("err", "Network error", String(err && err.message || err));
      setStatus("err", "offline");
    }).finally(function () {
      state.building = false;
      $("btn-rebuild").disabled = false;
    });
  }

  function scheduleRebuild() {
    state.dirty = true;
    clearTimeout(state.timer);
    state.timer = setTimeout(runRebuild, 650);
  }

  function runRebuild() {
    clearTimeout(state.timer);
    var t0 = performance.now();
    build(state.files.map(function (p) { return { path: p, content: state.contents[p] || "" }; }),
      { elapsed: Math.round(performance.now() - t0), toast: false });
    state.dirty = false;
  }

  editor.addEventListener("input", function () {
    if (state.active) state.contents[state.active] = editor.value;
    updateGutter();
    scheduleRebuild();
  });
  editor.addEventListener("scroll", function () { gutter.scrollTop = editor.scrollTop; });
  editor.addEventListener("keydown", function (e) {
    if (e.key === "Tab") {
      e.preventDefault();
      var s = editor.selectionStart, en = editor.selectionEnd;
      editor.value = editor.value.slice(0, s) + "  " + editor.value.slice(en);
      editor.selectionStart = editor.selectionEnd = s + 2;
      if (state.active) state.contents[state.active] = editor.value;
      updateGutter();
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      runRebuild();
    }
  });

  $("btn-rebuild").addEventListener("click", runRebuild);
  $("btn-reset").addEventListener("click", function () {
    state.contents = Object.assign({}, state.original);
    selectFile(state.active);
    runRebuild();
    toast("Restored the original files");
  });

  window.addEventListener("message", function (event) {
    var data = event.data || {};
    if (data.source !== "supremeai-preview") return;
    if (data.type === "error" || data.type === "build-error") {
      showBanner("err", "Runtime error", (data.message || "") + (data.stack ? "\n" + data.stack : ""));
      setStatus("err", "runtime error");
    }
  });

  // boot
  if (BOOT.warnings && BOOT.warnings.length) {
    var bar = $("warnbar");
    bar.classList.add("show");
    bar.textContent = BOOT.warnings.join(" · ");
  }
  renderFiles();
  selectFile(state.active);
  metaLine();
  var initialUrl = state.lastOkUrl + "?t=" + Date.now();
  frame.src = initialUrl;
  $("btn-open").href = state.lastOkUrl;
  $("btn-zip").href = state.lastOkUrl.replace(/\/p\/([^/]+)$/, "/p/$1/download.zip");
  $("preview-meta").textContent = "sandboxed · no same-origin";
  setStatus("ok", "ready");
})();
</script>
</body>
</html>
"""


__all__ = ["render_studio_page", "studio_headers"]
