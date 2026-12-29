"""প্রিভিউ-এর জন্য নিরাপদ এরর পেজ (ইউজার-কোড/স্ট্যাক লিক করে না)।"""

from __future__ import annotations

import html


def render_error_page(message: str, *, title: str = "Preview unavailable") -> str:
    """আনন্দদায়ক, নিরাপদ এরর-পেজ (ইউজারের কোড/stack লিক করে না)।"""
    safe = html.escape(message)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{html.escape(title)}</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin:0; min-height:100vh; display:grid; place-items:center;
    font:15px/1.6 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;
    background:radial-gradient(120% 120% at 50% 0%,#111827 0%,#0b0f17 60%); color:#e5e7eb; }}
  .card {{ max-width:520px; padding:28px 30px; border-radius:16px; background:#111827cc;
    border:1px solid #ffffff14; box-shadow:0 20px 60px #0008; }}
  .dot {{ width:9px; height:9px; border-radius:99px; background:#f59e0b; display:inline-block; margin-right:8px; }}
  h1 {{ font-size:17px; margin:0 0 10px; letter-spacing:-.01em; }}
  p {{ margin:0; color:#9ca3af; }}
  code {{ background:#0b1220; border:1px solid #ffffff14; padding:2px 6px; border-radius:6px; color:#cbd5e1; }}
</style></head>
<body><div class="card"><h1><span class="dot"></span>{html.escape(title)}</h1>
<p>{safe}</p></div></body></html>"""


__all__ = ["render_error_page"]
