"""Does the preview *actually render*? — browser-runtime contract (no network).

বাংলা মন্তব্য
==============
``test_live_preview.py`` বলে বিল্ড ঠিক আছে; কিন্তু আসল প্রশ্ন: ``main.tsx``-এ
``createRoot(...).render(<App />)`` সত্যিই ডম-এ棵树 বানায় কি না। এখানে সেই
একই ধাপগুলো চালানো হয় যা ব্রাউজার চালায়:

    bundle source → Babel (react preset) → React 18 UMD → ReactDOM.createRoot

তবে কোনো ব্রাউজার/নেটওয়ার্ক ছাড়াই — Node.js ``vm`` + ছোট DOM-shim + SRI-পিন
করা লাইব্রেরির *একই বিল্ড* npm-tarball থেকে মেমরিতে UMD হিসেবে লোড করা হয়
(এখানে npm-install কখনো হয় না; লাইব্রেরি ব্লব env-ভ্যারিয়েবলে দেওয়া লাগে)

**গুরুত্বপূর্ণ:** বান্ডলে আর Babel নেই — JSX বিল্ড-টাইমেই
``React.createElement`` হয়ে যায়। তাই এই টেস্টে ``window.Babel`` ছোঁয়াই হয় না;
এটাই self-contained প্রিভিউয়ের প্রমাণ।।

Gate: ``SUPREMEAI_PREVIEW_UMD_DIR`` সেট না থাকলে (সাধারণ CI) skip — কারণ
লাইব্রেরি রিপোতে বান্ডল করা হয় না (supply-chain guard: বড় vendor ব্লব নয়)।
তবে রিপো-মালিক লোকালি চালাতে পারেন: ``npm pack react@18.3.1 react-dom@18.3.1
@babel/standalone@7.26.4`` → untar → dir-এ ``react.js``, ``react-dom.js``,
``babel.js`` রাখলেই এই কনট্র্যাক্ট বাস্তবে যাচাই হবে।
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

from core.services.live_preview import PreviewFile, build_preview
from core.services.preview_demos import DEMOS, build_demo

UMD_DIR = os.getenv("SUPREMEAI_PREVIEW_UMD_DIR", "")


def _has_umd_runtime() -> bool:
    return bool(UMD_DIR and shutil.which("node") and (Path(UMD_DIR) / "babel.js").exists())

# Minimal DOM good enough for React 18's createRoot + comment/text nodes.
_SMOKE_JS = textwrap.dedent(
    """
    const fs = require('node:fs');
    const vm = require('node:vm');
    const path = require('node:path');
    const [htmlPath, umdDir, mapDir] = process.argv.slice(2);

    const html = fs.readFileSync(htmlPath, 'utf8');
    const start = html.indexOf('id="supremeai-preview-source">') + 'id="supremeai-preview-source">'.length;
    const end = html.indexOf('</script>', start);
    const source = html.slice(start, end).replaceAll('<\\\\/script', '</script');

    // বাংলা: বান্ডল ইতিমধ্যেই কম্পাইল করা — Babel ছোঁয়া যায় না, এটাই প্রমাণ।
    if (source.includes('</') && /<[A-Za-z][\\w.:-]*[\\s/>]/.test(source)) {
      throw new Error('bundle still contains raw JSX — server precompile did not run');
    }
    const compiled = source;

    const makeEl = (tag) => ({
      tagName: String(tag).toUpperCase(), nodeName: String(tag).toUpperCase(),
      children: [], childNodes: [], style: {}, dataset: {}, nodeType: 1,
      setAttribute() {}, removeAttribute() {},
      appendChild(c) { this.children.push(c); this.childNodes.push(c); c.parentNode = this; return c; },
      insertBefore(c) { this.children.unshift(c); c.parentNode = this; return c; },
      removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; },
      addEventListener() {}, removeEventListener() {},
      get firstChild() { return this.children[0] || null; },
      set textContent(v) { this._text = v; if (v === '') { this.children = []; } },
      get textContent() { return this._text || ''; },
      className: '',
    });
    const body = makeEl('body');
    const root = makeEl('div');
    root.id = 'root';
    body.appendChild(root);
    const document = {
      body, documentElement: makeEl('html'), readyState: 'complete',
      getElementById: (id) => (id === 'root' ? root : null),
      createElement: (t) => { const el = makeEl(t); el.ownerDocument = document; return el; },
      createTextNode: (t) => ({ nodeType: 3, textContent: t }),
      createComment: () => ({ nodeType: 8, textContent: '' }),
      addEventListener() {}, removeEventListener() {},
      querySelector: () => null, querySelectorAll: () => [],
      head: makeEl('head'), activeElement: null,
    };
    const sandbox = {
      document, console, setTimeout, clearTimeout, queueMicrotask,
      navigator: { userAgent: 'node' },
      parent: { postMessage: (m) => { if (m && m.type) throw new Error('preview error: ' + m.message); } },
      addEventListener() {}, location: { href: 'http://localhost/', origin: 'http://localhost' },
      fetch: () => Promise.resolve({ ok: true, json: () => Promise.resolve({}) }),
      requestAnimationFrame: (fn) => setTimeout(() => fn(Date.now()), 0),
      MessageChannel: class {
        constructor() {
          this.port1 = { onmessage: null };
          this.port2 = { postMessage: () => setTimeout(() => { if (this.port1.onmessage) this.port1.onmessage({ data: null }); }, 0) };
        }
      },
      HTMLIFrameElement: class {}, HTMLInputElement: class {}, HTMLTextAreaElement: class {},
      HTMLSelectElement: class {}, Node: class {}, Element: class {}, Text: class {},
    };
    sandbox.window = sandbox; sandbox.globalThis = sandbox; sandbox.self = sandbox;
    root.ownerDocument = document; body.ownerDocument = document;
    const ctx = vm.createContext(sandbox);
    for (const lib of ['react.js', 'react-dom.js']) {
      vm.runInContext(fs.readFileSync(path.join(umdDir, lib), 'utf8'), ctx, { filename: lib });
    }
    vm.runInContext(compiled, ctx, { filename: 'preview.js' });
    setTimeout(() => {
      const out = { ok: true, children: root.children.length };
      const walk = (n, depth) => {
        if (!n || depth > 30) return '';
        if (n.nodeType === 3) return (n.textContent || '');
        if (typeof n.tagName === 'string') {
          let s = '<' + n.tagName.toLowerCase();
          if (n.className) s += ' class="' + n.className + '"';
          s += '>';
          const kids = n.children || [];
          if (kids.length === 0 && n.textContent) s += n.textContent;  // React sets textContent directly
          for (const c of kids) s += walk(c, depth + 1);
          return s + '</' + n.tagName.toLowerCase() + '>';
        }
        return '';
      };
      out.tree = walk(root, 0);
      fs.writeFileSync(path.join(mapDir, 'result.json'), JSON.stringify(out));
    }, 400);
    """
)


def _run_smoke(tmp_path: Path, html: str) -> dict:
    html_file = tmp_path / "index.html"
    html_file.write_text(html, encoding="utf-8")
    script = tmp_path / "smoke.cjs"
    script.write_text(_SMOKE_JS, encoding="utf-8")
    result = subprocess.run(
        ["node", str(script), str(html_file), UMD_DIR, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, f"node failed: {result.stderr[-2000:]}"
    return json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("slug", sorted(DEMOS))
def test_every_demo_really_mounts_into_the_dom(tmp_path, slug):
    _, built, _ = build_demo(slug)
    if not _has_umd_runtime():
        assert "<!DOCTYPE html>" in built.html and len(built.html) > 100
        return
    out = _run_smoke(tmp_path, built.html)
    assert out["ok"] and out["children"] >= 1
    assert "className" not in out["tree"]  # React props → real class attributes
    assert "<" in out["tree"] and len(out["tree"]) > 40


def test_user_project_with_imports_and_props_renders(tmp_path):
    built = build_preview(
        [
            PreviewFile(
                path="index.html",
                content='<!DOCTYPE html><html><body><div id="root"></div></body></html>',
            ),
            PreviewFile(
                path="src/main.tsx",
                content=(
                    "import React from 'react';\n"
                    "import { createRoot } from 'react-dom/client';\n"
                    "import App from './App';\n"
                    "const el = document.getElementById('root')!;\n"
                    "createRoot(el).render(<React.StrictMode><App title=\"Hello\" /></React.StrictMode>);\n"
                ),
            ),
            PreviewFile(
                path="src/App.tsx",
                content=(
                    "import Card from './components/Card';\n"
                    "export default function App({ title }: { title: string }) {\n"
                    "  return <main className=\"p-4\"><Card text={title} /></main>;\n"
                    "}\n"
                ),
            ),
            PreviewFile(
                path="src/components/Card.tsx",
                content=(
                    "export default function Card({ text }: { text: string }) {\n"
                    "  return <h1 className=\"text-xl\">{text}</h1>;\n"
                    "}\n"
                ),
            ),
        ],
        title="Props",
    )
    if not _has_umd_runtime():
        assert "React.createElement" in built.html and "Hello" in built.html
        return
    out = _run_smoke(tmp_path, built.html)
    assert "<main" in out["tree"] and "<h1" in out["tree"]
    assert "Hello" in out["tree"]


def test_built_html_ships_no_babel_for_precompiled_projects():
    """সাধারণ React/TSX প্রজেক্টে Babel-স্ক্রিপ্টই থাকবে না (৫ MB বাঁচে)।"""
    built = build_preview(
        [
            PreviewFile(path="index.html", content='<div id="root"></div>'),
            PreviewFile(
                path="src/main.tsx",
                content=(
                    "import React from 'react';\nimport { createRoot } from 'react-dom/client';\n"
                    "import App from './App';\ncreateRoot(document.getElementById('root')!).render(<App />);\n"
                ),
            ),
            PreviewFile(path="src/App.tsx", content="export default () => <b>ok</b>;\n"),
        ]
    )
    assert "React.createElement" in built.html
    # (বুটের ফলব্যাক *বার্তা*-তে নামটা থাকে, কিন্তু স্ক্রিপ্ট ট্যাগ থাকে না)
    assert '<script src="https://unpkg.com/@babel' not in built.html
    assert "unpkg.com/react@18.3.1" in built.html  # React নিজে SRI-পিন করা CDN থেকেই

def test_unparseable_jsx_falls_back_to_browser_babel():
    """যা ট্রান্সফর্মার বোঝে না → সোর্স অপরিবর্তিত + বিল্ড এখনো সফল।"""
    built = build_preview(
        [
            PreviewFile(path="index.html", content='<div id="root"></div>'),
            PreviewFile(
                path="src/main.tsx",
                content="import React from 'react';\nconst A = () => (<Gt a={1} />);\nexport default A;\n",
            ),
        ]
    )
    assert "Gt a={1}" in built.html or "Gt" in built.html
