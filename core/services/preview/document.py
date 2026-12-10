"""HTML শেল — sandbox-নিরাপদ document, এরর-ব্রিজ ও কম্পাইল-বুট।

বাংলা: ব্রাউজারে চলে এমন একটাই ডকুমেন্ট তৈরি করি। বান্ডল সাধারণত *আগেই*
কম্পাইল করা (server-side JSX precompile), তাই Babel শুধু ফলব্যাক — ব্লকড/অফলাইন
নেটওয়ার্কেও প্রিভিউ সাদা স্ক্রিন নয়, স্পষ্ট বার্তা দেখায়।
"""

from __future__ import annotations

import html

from core.services.preview.limits import (
    BABEL_CDN,
    CDN_SCRIPTS,
    PREVIEW_SELF_CONTAINED,
)

__all__ = ["_STANDALONE_APP_BODY"]

_STANDALONE_APP_BODY = """
<div id="root"></div>
<noscript>This preview needs JavaScript enabled.</noscript>
"""
# ব্রাউজার-এরর (runtime exception / unhandled rejection) parent-এ postMessage করে —
# preview UI সেটা ব্যানারে দেখায়। কোনো user-data সার্ভারে যায় না।
_ERROR_BRIDGE = """<script>
(function () {
  function send(kind, message, stack) {
    try { parent.postMessage({ source: 'supremeai-preview', type: kind, message: String(message || ''), stack: String(stack || '').slice(0, 4000) }, '*'); } catch (e) {}
  }
  window.addEventListener('error', function (e) { send('error', e.message, e.error && e.error.stack); });
  window.addEventListener('unhandledrejection', function (e) { var r = e.reason || {}; send('error', r.message || r, r.stack); });
})();
</script>"""

# বাংলা: বান্ডল সাধারণত ইতিমধ্যেই কম্পাইল করা (সার্ভারে JSX precompile) — তাই
# এখানে Babel কেবল *ব্যাকআপ*। ``window.Babel`` না থাকলে সাদা স্ক্রিন নয়, স্পষ্ট
# বার্তা; আর হোস্ট যদি self-heal দেয় (``__SUPREMEAI_SELF_HEAL__``) সেটি চালাই।
_COMPILE_BOOT = """
<script>
(function () {
  var SRC_ID = 'supremeai-preview-source';
  function fail(title, detail) {
    var host = document.getElementById('supremeai-compile-error');
    if (!host) {
      host = document.createElement('div');
      host.id = 'supremeai-compile-error';
      host.setAttribute('style', 'position:relative;margin:0;padding:22px 24px;font:14px/1.6 ui-sans-serif,system-ui,sans-serif;color:#fecdd3;background:#1f1013;border-bottom:1px solid #7f1d1d26;');
      document.body.insertBefore(host, document.body.firstChild);
    }
    host.textContent = '';
    var h = document.createElement('strong');
    h.textContent = title;
    h.style.display = 'block';
    h.style.color = '#fda4af';
    var pre = document.createElement('pre');
    pre.textContent = detail;
    pre.style.cssText = 'margin:8px 0 0;white-space:pre-wrap;font:12px/1.55 ui-monospace,SFMono-Regular,Menlo,monospace;color:#fca5a5;';
    host.appendChild(h);
    host.appendChild(pre);
    try { parent.postMessage({ source: 'supremeai-preview', type: 'build-error', message: title + '\\n' + detail }, '*'); } catch (e) {}
  }
  function compile() {
    var node = document.getElementById(SRC_ID);
    if (!node) return;
    var code = node.textContent || '';
    var needsJsx = /<[A-Za-z][\\w.:-]*(\\s|\\/?>)/.test(code);
    if (!needsJsx) { (0, eval)(code); return; }
    if (!window.Babel) {
      if (window.__SUPREMEAI_SELF_HEAL__) { window.__SUPREMEAI_SELF_HEAL__(); return; }
      fail('JSX compiler unavailable', 'This preview needs @babel/standalone from unpkg.com but it could not load (offline or blocked). Rebuild the preview while online, or ask for a fully compiled build.');
      return;
    }
    try {
      var out = window.Babel.transform(code, {
        presets: [['react', { runtime: 'classic' }]],
        filename: 'preview.jsx',
        sourceType: 'script',
        retainLines: true
      }).code;
      (0, eval)(out);
    } catch (err) {
      fail('This project does not compile yet', (err && err.message) || String(err));
    }
  }
  function start() {
    try { compile(); } catch (err) {
      fail('Runtime error while starting the preview', (err && err.message) || String(err));
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
</script>
"""


def _script_safe(code: str) -> str:
    """``</script>`` যেন ইনলাইন স্ক্রিপ্ট-ব্লক আগেই বন্ধ না করে দেয়।"""
    return code.replace("</script", "<\\/script")


def _document(
    *,
    title: str,
    head_extra: str,
    style: str,
    body: str,
    script: str,
    warnings: list[str],
) -> str:
    # বাংলা: self-contained বিল্ডে (সার্ভারে JSX precompile) Babel লাগেই না —
    # ৫ MB CDN ডাউনলোড বাদ। শুধু precompile-ব্যর্থ ফাইল থাকলে (fail-soft) বা
    # operator ইচ্ছাকৃতভাবে বন্ধ করলে ব্যাকআপ হিসেবে দিই।
    # বাংলা: ``linking`` থেকে import করলে চক্র হয় (linking → document) — তাই
    # মডিউল-লেভেলে না করে একবার-এ peek করি।
    from core.services.preview import linking as _linking

    babel_tag = ""
    if script and (_linking._RESIDUAL_JSX or not PREVIEW_SELF_CONTAINED):
        babel_tag = (
            f'<script src="{BABEL_CDN["url"]}" integrity="{BABEL_CDN["integrity"]}" '
            'crossorigin="anonymous"></script>'
        )
    source_block = (
        f'<script type="text/plain" id="supremeai-preview-source">{_script_safe(script)}</script>'
        if script
        else ""
    )
    boot = _COMPILE_BOOT if script else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{html.escape(title)}</title>
<script>window.__SUPREMEAI_PREVIEW__ = true;</script>
{head_extra}
{babel_tag}
<style>
{style}
</style>
</head>
<body>
{body}
{_ERROR_BRIDGE}
{source_block}
{boot}
</body>
</html>
"""
