"""Preview Studio-র self-contained HTML টেমপ্লেট।

বাংলা মন্তব্য: আগে এই ~৩৭০ লাইনের টেমপ্লেট :mod:`.preview_studio`-এর ভেতরেই ছিল,
ফলে ফাইল-বাজেট (≤300 লাইন) ছাড়িয়ে যেত। টেমপ্লেট ও লজিক আলাদা রাখলে লজিক
পড়া/টেস্ট করা সহজ, আর 템প্লেটে কেবল ``__TITLE__`` / ``__PREVIEW_ID__`` /
``__BOOTSTRAP__`` প্লেসহোল্ডার থাকে।
"""

from __future__ import annotations

from core.services.studio_css import STUDIO_CSS
from core.services.studio_js import STUDIO_JS

__all__ = ["STUDIO_TEMPLATE"]

_SHELL = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>__TITLE__ · Live Preview Studio</title>
<style>__CSS__</style>
</head>
<body>
<header>
  <div class="brand"><span class="dot"></span> Live Preview Studio</div>
  <div class="meta" id="meta"></div>
  <div class="actions">
    <button class="btn" id="run" title="Rebuild (Ctrl/Cmd+S)">⟳ Rebuild</button>
    <button class="btn ghost" id="reset" title="Reset to AI version">↺ Reset</button>
    <button class="btn ghost" id="zip" title="Download all files as zip">⭳ Zip</button>
    <button class="btn ghost" id="popout" title="Open preview in new tab">↗ New tab</button>
  </div>
</header>
<main>
  <aside id="files">
    <div class="side-label">Files</div>
    <ul id="filelist"></ul>
    <div class="side-label">Warnings</div>
    <ul id="warns" class="warns"></ul>
  </aside>
  <section id="editor">
    <div class="tabs"><span class="tab active" id="tab"></span><span class="lang" id="lang"></span></div>
    <div class="wrap">
      <pre class="gutter" id="gutter"></pre>
      <textarea id="code" spellcheck="false" autocapitalize="off" autocomplete="off"></textarea>
    </div>
    <div class="status" id="status"></div>
  </section>
  <section id="frame">
    <iframe id="preview" sandbox="allow-scripts allow-forms allow-popups allow-modals allow-downloads"></iframe>
  </section>
</main>
<div class="toast" id="toast"></div>
<script>__JS__</script>
</body>
</html>
"""

STUDIO_TEMPLATE = (
    _SHELL.replace("__CSS__", STUDIO_CSS).replace("__JS__", STUDIO_JS)
)
