"""Preview Studio-র ব্রাউজার-স্ক্রিপ্ট (একটি string constant)।

বাংলা মন্তব্য: ফাইল-ট্যাব, debounce-rebuild, Ctrl/Cmd+S, reset, zip — সবই
এখানে। গ্লোবাল ``BOOTSTRAP`` :func:`core.services.preview_studio.render_studio_page`
ইনজেক্ট করে।
"""

from __future__ import annotations

__all__ = ["STUDIO_JS"]

STUDIO_JS = r"""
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
"""
