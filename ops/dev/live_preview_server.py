#!/usr/bin/env python3
"""Run the SupremeAI API with the Live Preview lab (dev/demo server).

বাংলা মন্তব্য
==============
``python scripts/dev/live_preview_server.py`` চালালেই পূর্ণ core app বুট হয়
(একই রাউটার-রেজিস্ট্রি, একই মিডলওয়্যার) এবং ``/preview-lab``-এ একটি ছোট
গ্যালারি পেজ যুক্ত হয় — সেখানে বিল্ট-ইন ডেমোগুলো (weather, tasks) সত্যিকারের
iframe-এ চলে, প্রতিটি স্টুডিও-এডিটর-সহ।

এই বাড়তি রুটটি **কেবল এই ডেভ-স্ক্রিপ্টে** অ্যাড হয় (``app.router``-এ runtime
সংযোজন) — ``apps.core.app``/প্রোডাকশন সারফেসে কোনো নতুন পাবলিক পেজ যোগ হয় না।
ব্রাউজার-প্রিভিউ হোস্ট (``*.e2b.app``) সামলাতে ``ALLOWED_HOSTS``/``ALLOWED_ORIGINS``
env runtime-এ সেট করা হয়, কেবল dev-এ।

Usage:
    python scripts/dev/live_preview_server.py [--port 8010] [--host 0.0.0.0]
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
for path in (str(REPO_ROOT), str(REPO_ROOT / "core")):
    if path not in sys.path:
        sys.path.insert(0, path)

LAB_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>SupremeAI · Live Preview Lab</title>
<style>
  :root { color-scheme: dark; --line:#ffffff14; --muted:#94a3b8;
          --sans: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  * { box-sizing: border-box; }
  body { margin:0; font-family:var(--sans); color:#e5e7eb;
    background: radial-gradient(1100px 600px at 10% -10%, #312e8155, transparent 60%),
                radial-gradient(900px 500px at 110% 0%, #0e7490 40, transparent 60%), #0b0f17; }
  header { display:flex; align-items:center; gap:12px; padding:16px 22px; border-bottom:1px solid var(--line); flex-wrap:wrap; }
  .logo { width:26px; height:26px; border-radius:8px; background:linear-gradient(135deg,#6366f1,#22d3ee); box-shadow:0 0 28px #6366f155; }
  h1 { font-size:15px; margin:0; letter-spacing:-.01em; }
  .sub { color:var(--muted); font-size:12.5px; }
  .pill { margin-left:auto; font-size:11.5px; color:var(--muted); border:1px solid var(--line); padding:4px 10px; border-radius:999px; }
  main { display:grid; grid-template-columns:repeat(auto-fit,minmax(340px,1fr)); gap:18px; padding:20px 22px 40px; }
  .card { border:1px solid var(--line); border-radius:16px; overflow:hidden; background:#11182799;
    box-shadow:0 24px 60px #0006; display:flex; flex-direction:column; min-height:0; }
  .card header { padding:12px 14px; display:flex; align-items:center; gap:10px; border-bottom:1px solid var(--line); }
  .card h2 { font-size:13.5px; margin:0; }
  .card p { margin:2px 0 0; font-size:11.5px; color:var(--muted); }
  .actions { margin-left:auto; display:flex; gap:6px; }
  a.btn { font-size:11.5px; color:#c7d2fe; text-decoration:none; border:1px solid #6366f155;
    background:#6366f11f; padding:5px 9px; border-radius:8px; white-space:nowrap; }
  a.btn:hover { background:#6366f133; }
  iframe { width:100%; height:420px; border:0; background:#0f172a; }
  footer { padding:0 22px 26px; color:#64748b; font-size:11.5px; }
  code { background:#0b1220; border:1px solid var(--line); border-radius:6px; padding:1px 6px; }
</style>
</head>
<body>
<header>
  <div class="logo"></div>
  <div>
    <h1>Live Preview Lab</h1>
    <div class="sub">real builds · real React · sandboxed iframes — no external setup</div>
  </div>
  <span class="pill">GET /api/v1/preview/demo</span>
</header>
<main id="grid"></main>
<footer>
  API: <code>POST /api/v1/preview</code> (auth) · <code>POST /api/v1/preview/from-artifact</code> ·
  <code>GET /api/v1/preview/p/{id}/studio</code>. User code runs in the browser only.
</footer>
<script>
(async function () {
  const grid = document.getElementById('grid');
  let demos = [];
  try { demos = await (await fetch('/api/v1/preview/demo')).json(); } catch (e) {}
  if (!demos.length) {
    grid.innerHTML = '<p style="color:#f87171">No demos available.</p>';
    return;
  }
  for (const demo of demos) {
    const card = document.createElement('section');
    card.className = 'card';
    const head = document.createElement('header');
    head.innerHTML =
      '<div><h2>' + demo.title + '</h2><p>' + demo.summary + '</p></div>' +
      '<div class="actions"><a class="btn" target="_blank" rel="noopener" href="' + demo.url + '">↗ raw</a></div>';
    const frame = document.createElement('iframe');
    frame.src = demo.url;
    frame.title = demo.title;
    frame.loading = 'lazy';
    frame.sandbox = 'allow-scripts allow-forms allow-popups allow-modals';
    card.appendChild(head);
    card.appendChild(frame);
    grid.appendChild(card);
  }
})();
</script>
</body>
</html>
"""


LAB_CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; frame-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'self'"
)


def _install_lab_route(app) -> None:
    from fastapi.responses import HTMLResponse

    @app.get("/preview-lab", include_in_schema=False)
    async def preview_lab() -> HTMLResponse:  # pragma: no cover - dev server only
        # বাংলা: এই পেজটাই ফ্রেম-হোস্ট — তাই DENY/`frame-src 'self'` নয়, নিজের
        # নীতি নিজেই ঠিক করে (একই document-এ inline script + same-origin iframe)।
        return HTMLResponse(
            LAB_HTML,
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": LAB_CSP,
                "X-Frame-Options": "SAMEORIGIN",
            },
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="SupremeAI API + Live Preview lab (dev)")
    parser.add_argument("--host", default=os.getenv("HOST", "0.0.0.0"))  # nosec B104 - dev preview server; external reach via e2b proxy is the point, HOST env overrides
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8010")))
    parser.add_argument("--reload", action="store_true", help="uvicorn auto-reload (dev only)")
    args = parser.parse_args()

    # Dev-only defaults — production behavior অপরিবর্তিত (env-driven)
    os.environ.setdefault("ENV", "local")
    os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
    os.environ.setdefault("SUPABASE_ALLOW_DB_DEGRADATION", "true")
    # ব্রাউজার-প্রিভিউ হোস্ট (proxy) সামলাতে dev-এ allowlist; prod-এ operator-নির্ধারিত
    hosts = os.environ.setdefault("ALLOWED_HOSTS", "e2b.app,localhost,127.0.0.1,0.0.0.0")
    os.environ.setdefault(
        "ALLOWED_ORIGINS",
        ",".join(f"https://{h}" if not h.startswith("http") else h for h in hosts.split(",")),
    )

    import uvicorn

    from apps.core.app import app
    from apps.core.config import settings

    _install_lab_route(app)
    # dev-only: lab পেজটি public-paths-এ যোগ (auth/CSRF middleware 403 না দেয়)
    try:
        paths = list(settings.supremeai_public_paths)
        if "/preview-lab" not in paths:
            settings.supremeai_public_paths = [*paths, "/preview-lab"]
    except (AttributeError, TypeError) as exc:  # pragma: no cover - defensive typing
        # বাংলা: settings-এ পাথ-লিস্ট না থাকলে lab পেজ auth-এর পেছনে পড়ে 403 দিত —
        # নীরবে গিলে না ফেলে স্পষ্ট সতর্কতা; dev-টুল, তাই বন্ধ করি না।
        print(f"  ⚠  /preview-lab কে public path-এ যোগ করা যায়নি: {exc}")

    print("─" * 72)
    print("  SupremeAI Live Preview lab")
    print(f"  lab      → http://{args.host}:{args.port}/preview-lab")
    print(f"  demos    → http://{args.host}:{args.port}/api/v1/preview/demo")
    print(f"  weather  → http://{args.host}:{args.port}/api/v1/preview/demo/weather")
    print("─" * 72)
    uvicorn.run(app, host=args.host, port=args.port, reload=args.reload, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
