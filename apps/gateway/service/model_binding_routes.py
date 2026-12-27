"""Admin routes: DB-backed key→model bindings + relay quarantine control.

সব রুট superadmin-gated (X-Superadmin-Key, fail-closed) — admin_squad_routes
এর সাথে অভিন্ন চুক্তি। ড্যাশবোর্ড: GET /admin/model-bindings/ui একটি ফাইলের
HTML পেজ (নতুন build-step নেই) — সেখান থেকে binding তৈরি/এডিট/মুছে ফেলা যায়,
"কোন API key-তে কোন কোন model চলে" এক নজরে দেখা যায়, আর মৃত রিলের quarantine
পরীক্ষা/পরিষ্কার করা যায়।

সৎ-deny চুক্তি: binding কখনো route-approval প্রশস্ত করে না (store-এ
bound_models মডেল করে) — dashboard-এ model যোগ করলেও free-route policy-তে
অনুমোদিত না থাকলে serving সৎ 503-ই দেবে।
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import HTMLResponse

from . import model_binding_store as store
from . import relay_health
from .route_seam import seam as _seam

logger = logging.getLogger("supremeai.model_binding_routes")
router = APIRouter()


def _require_superadmin(x_superadmin_key: Optional[str]) -> None:
    if not _seam("SUPERADMIN_KEY") or x_superadmin_key != _seam("SUPERADMIN_KEY"):
        raise HTTPException(status_code=403, detail="Superadmin access required (key missing or invalid)")


@router.get("/admin/model-bindings")
async def admin_model_bindings(
    x_superadmin_key: Optional[str] = Header(None, alias="X-Superadmin-Key"),
):
    """Full view: bindings + provider catalog ("kon key te kon model") + relay state."""
    _require_superadmin(x_superadmin_key)
    try:
        from .key_type_policy import admin_summary as key_type_summary
    except ImportError:  # pragma: no cover — flat deploy layout
        from key_type_policy import admin_summary as key_type_summary  # type: ignore[no-redef]
    return {
        "status": store.status_snapshot(),
        "bindings": store.list_bindings(),
        "catalog": store.catalog_summary(),
        "key_types": key_type_summary(),
        "audit_tail": store.recent_audit(20),
        "relay": relay_health.snapshot(),
        "relay_cooldown_s": relay_health._cooldown_s(),
    }


@router.put("/admin/model-bindings/{binding_key:path}")
async def admin_model_binding_put(
    binding_key: str,
    payload: Dict[str, Any],
    x_superadmin_key: Optional[str] = Header(None, alias="X-Superadmin-Key"),
):
    """Create/update a binding; applies to in-process routers immediately."""
    _require_superadmin(x_superadmin_key)
    body = dict(payload or {})
    body.setdefault("scope", binding_key.split(":", 1)[0] if ":" in binding_key else "provider")
    body.setdefault("label", binding_key.split(":", 1)[1] if ":" in binding_key else "")
    # বাংলা: binding_key URL-এ ফর্ম-এ যা আছে সেটাই authority — body-র label/scope
    # শুধু না দিলে পূরণ হয়; দিলে প্রাধান্য পায় (self-consistency পরীক্ষা নিচে)।
    try:
        binding = store.validate_binding_payload(body)
        if binding["binding_key"] != binding_key:
            raise HTTPException(
                status_code=400,
                detail=f"binding_key mismatch: path '{binding_key}' vs payload '{binding['binding_key']}'",
            )
        saved = store.upsert_binding(binding, actor="superadmin")
    except HTTPException:
        raise
    except ValueError as exc:
        # #1840 doctrine: validation detail is a fixed contract literal —
        # the exception message stays server-side (log), never in the body.
        logger.error("binding payload invalid: %s: %s", type(exc).__name__, exc)
        raise HTTPException(status_code=400, detail="Invalid binding payload") from exc
    except Exception as exc:  # noqa: BLE001 — DB failure is honest 500, not silent
        logger.error("binding upsert failed: %s: %s", type(exc).__name__, exc)
        raise HTTPException(status_code=500, detail="Binding store unavailable") from exc
    applied = store.apply_to_runtime(actor="superadmin")
    return {"status": "saved", "binding": saved, "applied": applied}


@router.delete("/admin/model-bindings/{binding_key:path}")
async def admin_model_binding_delete(
    binding_key: str,
    x_superadmin_key: Optional[str] = Header(None, alias="X-Superadmin-Key"),
):
    """Remove a binding → serving falls back to env defaults (TTL ≤ 5s)."""
    _require_superadmin(x_superadmin_key)
    try:
        deleted = store.delete_binding(binding_key, actor="superadmin")
    except Exception as exc:  # noqa: BLE001
        logger.error("binding delete failed: %s: %s", type(exc).__name__, exc)
        raise HTTPException(status_code=500, detail="Binding store unavailable") from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="No such binding")
    return {"status": "deleted", "binding_key": binding_key}


@router.get("/admin/relay/health")
async def admin_relay_health(
    x_superadmin_key: Optional[str] = Header(None, alias="X-Superadmin-Key"),
):
    """Stealth relay quarantine state (who is down, why, for how long)."""
    _require_superadmin(x_superadmin_key)
    return {
        "relays": relay_health.snapshot(),
        "cooldown_s": relay_health._cooldown_s(),
        "failure_threshold": relay_health._threshold(),
    }


@router.post("/admin/relay/refresh")
async def admin_relay_refresh(
    x_superadmin_key: Optional[str] = Header(None, alias="X-Superadmin-Key"),
):
    """Purge quarantines → the next request half-open-probes the relay live."""
    _require_superadmin(x_superadmin_key)
    cleared = relay_health.purge()
    logger.info("relay_health: admin purge cleared %s quarantines", cleared)
    return {"status": "purged", "cleared": cleared}


_DASHBOARD_HTML = """<!doctype html>
<html lang="bn">
<head>
<meta charset="utf-8">
<title>SupremeAI · Model Bindings</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root { --bg:#0b0f14; --panel:#121821; --line:#223042; --text:#e6edf3; --muted:#8b98a5; --ok:#3fb27f; --bad:#e5534b; --acc:#58a6ff; }
  body { background:var(--bg); color:var(--text); font:14px/1.5 system-ui, sans-serif; margin:0; padding:24px; }
  h1 { font-size:18px; margin:0 0 4px; } .sub { color:var(--muted); margin-bottom:18px; }
  .panel { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:16px; margin-bottom:18px; }
  table { width:100%; border-collapse:collapse; } th,td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); font-size:13px; }
  th { color:var(--muted); font-weight:600; }
  input, select, button, textarea { background:#0b0f14; color:var(--text); border:1px solid var(--line); border-radius:6px; padding:6px 8px; font:13px system-ui; }
  button { cursor:pointer; } button:hover { border-color:var(--acc); }
  .ok { color:var(--ok); } .bad { color:var(--bad); } .muted { color:var(--muted); }
  .grid { display:grid; grid-template-columns: repeat(auto-fill, minmax(280px,1fr)); gap:10px; }
  .kv { background:#0b0f14; border:1px solid var(--line); border-radius:8px; padding:10px; }
  code { color:var(--acc); }
  #msg { margin-left:12px; }
</style>
</head>
<body>
<h1>SupremeAI — Key → Model Bindings</h1>
<div class="sub">DB overlay (TTL 5s) · binding কখনো route-approval প্রশস্ত করে না · সব রুট superadmin-key gated</div>

<div class="panel">
  <b>Relay quarantine</b> <span id="relayMsg" class="muted"></span>
  <table id="relayTable"><thead><tr><th>relay</th><th>state</th><th>down (s)</th><th>last</th><th>reason</th></tr></thead><tbody></tbody></table>
  <div style="margin-top:8px"><button onclick="purgeRelay()">Refresh relays (probe now)</button></div>
</div>

<div class="panel">
  <b>Bindings</b>
  <table id="bindTable"><thead><tr><th>binding_key</th><th>provider</th><th>models</th><th>default</th><th>enabled</th><th>actions</th></tr></thead><tbody></tbody></table>
</div>

<div class="panel">
  <b>নতুন / এডিট binding</b>
  <div class="grid" style="margin-top:8px">
    <div class="kv"><label>binding_key<br><input id="bk" placeholder="provider:gemini"></label></div>
    <div class="kv"><label>provider<br><input id="bp" placeholder="gemini"></label></div>
    <div class="kv"><label>models (comma)<br><input id="bm" placeholder="gemini-flash-lite-latest, gemini-2.5-flash"></label></div>
    <div class="kv"><label>default_model<br><input id="bd" placeholder="gemini-flash-lite-latest"></label></div>
    <div class="kv"><label>vision_models (comma, ঐচ্ছিক)<br><input id="bv" placeholder=""></label></div>
    <div class="kv"><label>rate/min (ঐচ্ছিক)<br><input id="br" type="number" placeholder=""></label></div>
    <div class="kv"><label>note<br><input id="bn" placeholder="কেন বদলালেন"></label></div>
  </div>
  <div style="margin-top:10px">
    <button onclick="saveBinding()">Save + Apply live</button>
    <span id="msg"></span>
  </div>
</div>

<div class="panel">
  <b>Key types — কোন type-এর key-তে কোন কোন model</b> (#2596 E2 catalog SSOT)
  <table id="typeTable"><thead><tr><th>type</th><th>lane</th><th>models</th><th>budget</th><th>বিবরণ</th></tr></thead><tbody></tbody></table>
</div>

<div class="panel">
  <b>Provider catalog — কোন key-তে কোন model</b>
  <div id="catalog" class="grid"></div>
</div>

<script>
let KEY = localStorage.getItem("supremeai_superadmin") || "";
async function api(method, path, body) {
  const res = await fetch(path, { method, headers: { "X-Superadmin-Key": KEY }, body: body ? JSON.stringify(body) : undefined });
  if (res.status === 403 && !KEY) { KEY = prompt("X-Superadmin-Key:"); localStorage.setItem("supremeai_superadmin", KEY); return api(method, path, body); }
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.status);
  return res.json();
}
function esc(s) { return String(s ?? "").replace(/[&<>"]/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;" }[c])); }
async function load() {
  try {
    const data = await api("GET", "/admin/model-bindings");
    const rb = document.querySelector("#relayTable tbody"); rb.innerHTML = "";
    (data.relay || []).forEach(r => { rb.innerHTML += `<tr><td>${esc(r.relay)}</td><td class="${r.state==='down'?'bad':'ok'}">${esc(r.state)}</td><td>${esc(r.down_remaining_s)}</td><td>${esc(r.last_status)}</td><td>${esc(r.last_reason)}</td></tr>`; });
    if (!(data.relay||[]).length) rb.innerHTML = `<tr><td colspan="5" class="muted">কোনো relay পর্যবেক্ষিত নয়</td></tr>`;
    const bb = document.querySelector("#bindTable tbody"); bb.innerHTML = "";
    (data.bindings || []).forEach(b => { bb.innerHTML += `<tr><td><code>${esc(b.binding_key)}</code></td><td>${esc(b.provider)}</td><td>${esc((b.models||[]).join(", "))}</td><td>${esc(b.default_model)}</td><td class="${b.enabled?'ok':'muted'}">${b.enabled?'yes':'no'}</td><td><button onclick="delBinding('${esc(b.binding_key)}')">delete</button></td></tr>`; });
    if (!(data.bindings||[]).length) bb.innerHTML = `<tr><td colspan="6" class="muted">binding নেই — env default চলছে (zero-risk overlay)</td></tr>`;
    const tb = document.querySelector("#typeTable tbody"); tb.innerHTML = "";
    const types = (data.key_types && data.key_types.types) || {};
    Object.entries(types).forEach(([name, t]) => {
      const models = (t.models || []).join(", ") || "<span class='muted'>(none — train-lane key, no chat serving)</span>";
      const budget = t.rate_limit ? `${t.rate_limit.max_requests}/${t.rate_limit.window_seconds || 60}s` : "(global)";
      tb.innerHTML += `<tr><td><code>${esc(name)}</code></td><td>${esc(t.lane)}</td><td>${models} <span class="muted">(${esc(t.model_count)})</span></td><td>${esc(budget)}</td><td>${esc(t.description_bn || "")}</td></tr>`;
    });
    if (!Object.keys(types).length) tb.innerHTML = `<tr><td colspan="5" class="muted">${esc((data.key_types && data.key_types.error) || "catalog খালি")}</td></tr>`;
    const cat = document.getElementById("catalog"); cat.innerHTML = "";
    Object.entries(data.catalog || {}).forEach(([p, c]) => {
      const keys = Object.entries(c.key_env_vars || {}).map(([k,v]) => `${k}: ${v ? '<span class="ok">set</span>' : '<span class="muted">unset</span>'}`).join("<br>") || "<span class='muted'>—</span>";
      const binding = c.binding ? `<code>${esc(c.binding.binding_key)}</code> → ${esc((c.binding.models||[]).join(", "))}` : "<span class='muted'>env default</span>";
      cat.innerHTML += `<div class="kv"><b>${esc(p)}</b>${c.web_slot?' <span class="muted">(web slot)</span>':''}<br><span class="muted">default:</span> <code>${esc(c.env_default_model||'')}</code><br><span class="muted">keys:</span><br>${keys}<br><span class="muted">binding:</span> ${binding}${c.squad?`<br><span class="muted">squad:</span> ${esc(c.squad.slots)} slots, learned ${esc(c.squad.learned_supported)}`:''}</div>`;
    });
    document.getElementById("relayMsg").textContent = `cooldown ${data.relay_cooldown_s ?? "?"}s`;
  } catch (e) { document.getElementById("msg").innerHTML = `<span class="bad">load failed: ${esc(e.message)}</span>`; }
}
async function saveBinding() {
  const scopeLabel = document.getElementById("bk").value.trim().split(":");
  const body = {
    scope: scopeLabel[0] || "provider",
    label: scopeLabel.slice(1).join(":"),
    provider: document.getElementById("bp").value.trim(),
    models: document.getElementById("bm").value.split(",").map(s => s.trim()).filter(Boolean),
    default_model: document.getElementById("bd").value.trim(),
    vision_models: document.getElementById("bv").value.split(",").map(s => s.trim()).filter(Boolean),
    rate_limit_per_min: document.getElementById("br").value ? parseInt(document.getElementById("br").value) : null,
    note: document.getElementById("bn").value.trim(),
    enabled: true,
  };
  try { const r = await api("PUT", `/admin/model-bindings/${encodeURIComponent(body.scope + ':' + body.label)}`, body);
    document.getElementById("msg").innerHTML = `<span class="ok">saved + applied (${r.applied?.details?.length || 0} surface updates)</span>`; load();
  } catch (e) { document.getElementById("msg").innerHTML = `<span class="bad">${esc(e.message)}</span>`; }
}
async function delBinding(k) { try { await api("DELETE", `/admin/model-bindings/${encodeURIComponent(k)}`); load(); } catch (e) { document.getElementById("msg").innerHTML = `<span class="bad">${esc(e.message)}</span>`; } }
async function purgeRelay() { try { const r = await api("POST", "/admin/relay/refresh"); document.getElementById("relayMsg").textContent = `purged ${r.cleared}`; load(); } catch (e) { document.getElementById("relayMsg").textContent = e.message; } }
load();
</script>
</body>
</html>"""


@router.get("/admin/model-bindings/ui", response_class=HTMLResponse)
async def admin_model_bindings_ui(
    x_superadmin_key: Optional[str] = Header(None, alias="X-Superadmin-Key"),
):
    """Single-file dashboard (no build step). Key can also be entered in-page."""
    if _seam("SUPERADMIN_KEY") and x_superadmin_key and x_superadmin_key != _seam("SUPERADMIN_KEY"):
        raise HTTPException(status_code=403, detail="Superadmin access required (key missing or invalid)")
    return HTMLResponse(_DASHBOARD_HTML)
