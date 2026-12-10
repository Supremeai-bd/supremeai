"""Preview Studio-র CSS (একটি string constant)।

বাংলা মন্তব্য: ইনলাইন ``<style>``-এর কনটেন্ট এখানে রাখা হয়েছে যাতে
:mod:`.studio_template` পড়া-যায় আর ফাইল-বাজেট মানা যায়।
"""

from __future__ import annotations

__all__ = ["STUDIO_CSS"]

STUDIO_CSS = r"""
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
"""
