"""model_binding_store.py — DB-backed key→model binding overlay (admin-editable).

বাংলা: আজ provider→model ম্যাপ কোথায় বাস করে?
- `PROVIDER_CONFIGS` (base_url + default_model) — import-এর সময় env থেকে হিমায়িত
- `SUPREMEAI_FREE_ROUTE_POLICY` (env HMAC policy) — deploy ছাড়া বদলানো যায় না
- squad slot-এর runtime শেখা (`preferred_model`) — প্রসেস মরলে হারায়

ফলে "key বদলাল, নতুন key অন্য model সমর্থন করে" — এখন code/env deploy লাগে।
এই স্টোর ওপরে একটা **overlay** দেয়: SQLite-এ admin dashboard থেকে binding
(provider বা নির্দিষ্ট key-slot → model তালিকা + default) এডিট করলে প্রায়
সাথে সাথে (TTL 5s) প্রযোজ্য হয় — কোনো redeploy ছাড়াই।

নিরাপত্তা চুক্তি (never widen approval):
- এই overlay কখনো approval-কে প্রশস্ত করে না। API provider-এ eligible তালিকা
  (`free_route_policy.approved_route` + catalog) খালি হলে binding কিছুই যোগ করে না —
  সৎ 503-ই থাকে। Binding শুধু **সংকুচিত** করতে পারে (eligible ∩ bound)।
- Web-slot provider (রিলে, catalog নেই) — সেখানে binding model তালিকা সরাসরি
  cascade order দেয় (dashboard-ই approval-এর স্থান)।

Fail-open: DB অনুপস্থিত/দূষিত হলে সব পাঠ অকার্যকর — gateway হুবহু আজকের
আচরণেই চলে। অর্থাৎ এই ফাইল নামানোই zero-risk rollout।
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("supremeai.model_bindings")

# বাংলা: dashboard এডিট করলে কত দ্রুত serving-এ পৌঁছাবে — ৫ সেকেন্ড TTL।
_CACHE_TTL_S = 5.0

_PATH_ENV = "SUPREMEAI_MODEL_BINDINGS_PATH"
_DSN_ENVS = ("SUPREMEAI_MODEL_BINDINGS_DSN", "SUPABASE_DATABASE_URL", "DATABASE_URL")
_DEFAULT_RELATIVE_PATH = "config/model_bindings.sqlite3"

_LOCK = threading.Lock()
_CACHE: Optional[Dict[str, Dict[str, Any]]] = None
_CACHE_AT: float = 0.0
_LAST_ERROR: str = ""

_VALID_SCOPES = frozenset({"provider", "key", "web"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS model_bindings (
  binding_key    TEXT PRIMARY KEY,
  scope          TEXT NOT NULL,
  provider       TEXT NOT NULL,
  key_label      TEXT NOT NULL DEFAULT '',
  models_json    TEXT NOT NULL,
  default_model  TEXT NOT NULL DEFAULT '',
  vision_json    TEXT NOT NULL DEFAULT '[]',
  rate_limit_per_min INTEGER,
  enabled        INTEGER NOT NULL DEFAULT 1,
  priority       INTEGER NOT NULL DEFAULT 100,
  note           TEXT NOT NULL DEFAULT '',
  updated_by     TEXT NOT NULL DEFAULT '',
  updated_at     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS binding_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL DEFAULT (datetime('now')),
  action TEXT NOT NULL,
  binding_key TEXT NOT NULL,
  actor TEXT NOT NULL DEFAULT '',
  payload TEXT NOT NULL DEFAULT ''
);
"""

_PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS model_bindings (
  binding_key    TEXT PRIMARY KEY,
  scope          TEXT NOT NULL,
  provider       TEXT NOT NULL,
  key_label      TEXT NOT NULL DEFAULT '',
  models_json    TEXT NOT NULL,
  default_model  TEXT NOT NULL DEFAULT '',
  vision_json    TEXT NOT NULL DEFAULT '[]',
  rate_limit_per_min INTEGER,
  enabled        INTEGER NOT NULL DEFAULT 1,
  priority       INTEGER NOT NULL DEFAULT 100,
  note           TEXT NOT NULL DEFAULT '',
  updated_by     TEXT NOT NULL DEFAULT '',
  updated_at     TEXT NOT NULL DEFAULT (NOW()::text)
);
CREATE TABLE IF NOT EXISTS binding_audit (
  id SERIAL PRIMARY KEY,
  ts TEXT NOT NULL DEFAULT (NOW()::text),
  action TEXT NOT NULL,
  binding_key TEXT NOT NULL,
  actor TEXT NOT NULL DEFAULT '',
  payload TEXT NOT NULL DEFAULT ''
);
"""


def _postgres_dsn() -> str:
    """Return Postgres DSN when configured (and explicit SQLite path env is not set)."""
    if os.getenv(_PATH_ENV, "").strip():
        return ""
    for name in _DSN_ENVS:
        val = os.getenv(name, "").strip()
        if val.startswith(("postgres://", "postgresql://")):
            return val
    return ""


def _pg_connect(dsn: str):
    import psycopg2
    import psycopg2.extras

    conn = psycopg2.connect(dsn, connect_timeout=5)
    with conn.cursor() as cur:
        cur.execute(_PG_SCHEMA)
    conn.commit()
    return conn, psycopg2.extras.RealDictCursor


def db_path() -> Path:
    raw = os.getenv(_PATH_ENV, "").strip()
    return Path(raw) if raw else Path(_DEFAULT_RELATIVE_PATH)


def last_error() -> str:
    return _LAST_ERROR


def _set_error(message: str) -> None:
    global _LAST_ERROR
    _LAST_ERROR = str(message)[:200]


def _connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error:
        pass
    conn.executescript(_SCHEMA)
    return conn


def _invalidate() -> None:
    global _CACHE, _CACHE_AT
    _CACHE = None
    _CACHE_AT = 0.0


def _load_all() -> Dict[str, Dict[str, Any]]:
    """Full binding table, TTL-cached; fail-open to empty on any problem."""
    global _CACHE, _CACHE_AT
    now = time.monotonic()
    if _CACHE is not None and now - _CACHE_AT <= _CACHE_TTL_S:
        return _CACHE
    try:
        with _LOCK:
            # বাংলা: double-check — লকের ভিতরে অন্য থ্রেড রিফ্রেশ করে থাকলে সেটাই নিই।
            if _CACHE is not None and time.monotonic() - _CACHE_AT <= _CACHE_TTL_S:
                return _CACHE
            dsn = _postgres_dsn()
            if dsn:
                conn, cursor_factory = _pg_connect(dsn)
                try:
                    with conn.cursor(cursor_factory=cursor_factory) as cur:
                        cur.execute("SELECT * FROM model_bindings")
                        rows = cur.fetchall()
                finally:
                    conn.close()
            else:
                conn = _connect()
                try:
                    rows = conn.execute("SELECT * FROM model_bindings").fetchall()
                finally:
                    conn.close()
            table: Dict[str, Dict[str, Any]] = {}
            for row in rows:
                try:
                    table[row["binding_key"]] = _row_to_binding(row)
                except (KeyError, ValueError, TypeError) as exc:
                    logger.warning("model_bindings: skipping corrupt row %s (%s)", row["binding_key"], type(exc).__name__)
            _CACHE = table
            _CACHE_AT = time.monotonic()
            _set_error("")
            return table
    except Exception as exc:  # noqa: BLE001 — fail-open for both SQLite and Postgres
        _set_error(f"{type(exc).__name__}: {exc}")
        logger.warning("model_bindings: store unavailable, falling back to env defaults (%s)", type(exc).__name__)
        _CACHE = {}
        _CACHE_AT = time.monotonic()
        return _CACHE


def _row_to_binding(row: sqlite3.Row) -> Dict[str, Any]:
    models = json.loads(row["models_json"])
    vision = json.loads(row["vision_json"] or "[]")
    if not isinstance(models, list) or not models or not all(isinstance(m, str) and m.strip() for m in models):
        raise ValueError("models must be a non-empty string list")
    if not isinstance(vision, list):
        raise ValueError("vision must be a list")
    return {
        "binding_key": row["binding_key"],
        "scope": row["scope"],
        "provider": row["provider"],
        "key_label": row["key_label"],
        "models": [m.strip() for m in models],
        "default_model": (row["default_model"] or "").strip(),
        "vision_models": [v for v in vision if isinstance(v, str)],
        "rate_limit_per_min": row["rate_limit_per_min"],
        "enabled": bool(row["enabled"]),
        "priority": int(row["priority"] or 0),
        "note": row["note"],
        "updated_by": row["updated_by"],
        "updated_at": row["updated_at"],
    }


# ── Validation ────────────────────────────────────────────────────────────────

def normalize_binding_key(scope: str, label: str) -> str:
    scope = (scope or "").strip().lower()
    label = (label or "").strip()
    if scope not in _VALID_SCOPES:
        raise ValueError(f"scope must be one of {sorted(_VALID_SCOPES)}")
    if not label:
        raise ValueError("binding label is required")
    return f"{scope}:{label}"


def validate_binding_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Admin PUT body → canonical binding dict. Raises ValueError on bad input."""
    scope = str(payload.get("scope") or "provider").strip().lower()
    provider = str(payload.get("provider") or "").strip().lower()
    label = str(payload.get("label") or payload.get("key_label") or "").strip()
    if not provider or not provider.replace("_", "").replace("-", "").isalnum():
        raise ValueError("provider must be a short alphanumeric slug (e.g. gemini)")
    if scope == "key" and not label:
        raise ValueError("scope 'key' needs the provider-key env label (e.g. GEMINI_API_KEY_2)")
    if scope == "provider":
        label = label or provider
    models_raw = payload.get("models")
    if not isinstance(models_raw, list) or not models_raw:
        raise ValueError("models must be a non-empty list of model slugs")
    models = [str(m).strip() for m in models_raw if str(m).strip()]
    if not models:
        raise ValueError("models must contain at least one usable slug")
    if len(set(models)) != len(models):
        raise ValueError("models contains duplicates")
    default_model = str(payload.get("default_model") or "").strip()
    if default_model and default_model not in models:
        raise ValueError("default_model must be one of models")
    vision = [str(v).strip() for v in (payload.get("vision_models") or []) if str(v).strip()]
    unknown_vision = [v for v in vision if v not in models]
    if unknown_vision:
        raise ValueError(f"vision_models must be a subset of models (unknown: {unknown_vision[:3]})")
    rate = payload.get("rate_limit_per_min")
    if rate is not None and (not isinstance(rate, int) or rate <= 0):
        raise ValueError("rate_limit_per_min must be a positive integer")
    priority = payload.get("priority", 100)
    if not isinstance(priority, int):
        raise ValueError("priority must be an integer")
    enabled = payload.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    binding_key = normalize_binding_key(scope, label)
    return {
        "binding_key": binding_key,
        "scope": scope,
        "provider": provider,
        "key_label": label,
        "models": models,
        "default_model": default_model or models[0],
        "vision_models": vision,
        "rate_limit_per_min": rate,
        "enabled": enabled,
        "priority": priority,
        "note": str(payload.get("note") or "")[:300],
    }


# ── Public CRUD ───────────────────────────────────────────────────────────────

def list_bindings(include_disabled: bool = True) -> List[Dict[str, Any]]:
    table = _load_all()
    rows = [dict(v) for v in table.values()]
    if not include_disabled:
        rows = [r for r in rows if r["enabled"]]
    rows.sort(key=lambda r: (r["priority"], r["binding_key"]))
    return rows


def get_binding(binding_key: str) -> Optional[Dict[str, Any]]:
    return _load_all().get(binding_key)


def upsert_binding(binding: Dict[str, Any], actor: str = "admin") -> Dict[str, Any]:
    params = (
        binding["binding_key"], binding["scope"], binding["provider"], binding["key_label"],
        json.dumps(binding["models"]), binding["default_model"],
        json.dumps(binding["vision_models"]), binding["rate_limit_per_min"],
        1 if binding["enabled"] else 0, binding["priority"], binding["note"], actor,
    )
    audit_params = ("upsert", binding["binding_key"], actor, json.dumps(binding, default=str)[:1000])
    dsn = _postgres_dsn()
    if dsn:
        conn, _ = _pg_connect(dsn)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO model_bindings
                      (binding_key, scope, provider, key_label, models_json, default_model,
                       vision_json, rate_limit_per_min, enabled, priority, note, updated_by, updated_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW()::text)
                    ON CONFLICT(binding_key) DO UPDATE SET
                      scope=EXCLUDED.scope, provider=EXCLUDED.provider, key_label=EXCLUDED.key_label,
                      models_json=EXCLUDED.models_json, default_model=EXCLUDED.default_model,
                      vision_json=EXCLUDED.vision_json, rate_limit_per_min=EXCLUDED.rate_limit_per_min,
                      enabled=EXCLUDED.enabled, priority=EXCLUDED.priority, note=EXCLUDED.note,
                      updated_by=EXCLUDED.updated_by, updated_at=NOW()::text
                    """,
                    params,
                )
                cur.execute(
                    "INSERT INTO binding_audit (action, binding_key, actor, payload) VALUES (%s,%s,%s,%s)",
                    audit_params,
                )
            conn.commit()
        finally:
            conn.close()
    else:
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT INTO model_bindings
                  (binding_key, scope, provider, key_label, models_json, default_model,
                   vision_json, rate_limit_per_min, enabled, priority, note, updated_by, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
                ON CONFLICT(binding_key) DO UPDATE SET
                  scope=excluded.scope, provider=excluded.provider, key_label=excluded.key_label,
                  models_json=excluded.models_json, default_model=excluded.default_model,
                  vision_json=excluded.vision_json, rate_limit_per_min=excluded.rate_limit_per_min,
                  enabled=excluded.enabled, priority=excluded.priority, note=excluded.note,
                  updated_by=excluded.updated_by, updated_at=datetime('now')
                """,
                params,
            )
            conn.execute(
                "INSERT INTO binding_audit (action, binding_key, actor, payload) VALUES (?,?,?,?)",
                audit_params,
            )
            conn.commit()
        finally:
            conn.close()
    _invalidate()
    return dict(binding)


def delete_binding(binding_key: str, actor: str = "admin") -> bool:
    dsn = _postgres_dsn()
    if dsn:
        conn, _ = _pg_connect(dsn)
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM model_bindings WHERE binding_key = %s", (binding_key,))
                deleted = cur.rowcount > 0
                cur.execute(
                    "INSERT INTO binding_audit (action, binding_key, actor, payload) VALUES (%s,%s,%s,%s)",
                    ("delete", binding_key, actor, ""),
                )
            conn.commit()
        finally:
            conn.close()
    else:
        conn = _connect()
        try:
            cur = conn.execute("DELETE FROM model_bindings WHERE binding_key = ?", (binding_key,))
            conn.execute(
                "INSERT INTO binding_audit (action, binding_key, actor, payload) VALUES (?,?,?,?)",
                ("delete", binding_key, actor, ""),
            )
            conn.commit()
            deleted = cur.rowcount > 0
        finally:
            conn.close()
    _invalidate()
    return deleted


def recent_audit(limit: int = 50) -> List[Dict[str, Any]]:
    try:
        dsn = _postgres_dsn()
        if dsn:
            conn, cursor_factory = _pg_connect(dsn)
            try:
                with conn.cursor(cursor_factory=cursor_factory) as cur:
                    cur.execute(
                        "SELECT ts, action, binding_key, actor, payload FROM binding_audit ORDER BY id DESC LIMIT %s",
                        (int(limit),),
                    )
                    rows = cur.fetchall()
            finally:
                conn.close()
        else:
            conn = _connect()
            try:
                rows = conn.execute(
                    "SELECT ts, action, binding_key, actor, payload FROM binding_audit ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            finally:
                conn.close()
        return [dict(r) for r in rows]
    except Exception as exc:  # noqa: BLE001
        _set_error(f"{type(exc).__name__}: {exc}")
        return []


# ── Resolution (serving path) ────────────────────────────────────────────────

def resolve_binding(provider: str, key_label: str = "") -> Optional[Dict[str, Any]]:
    """Best enabled binding: exact key-scope match first, then provider scope."""
    table = _load_all()
    provider = (provider or "").lower()
    label = (key_label or "").strip()
    if label:
        exact = table.get(f"key:{label}")
        if exact and exact["enabled"] and exact["provider"] == provider:
            return exact
    provider_binding = table.get(f"provider:{provider}")
    if provider_binding and provider_binding["enabled"]:
        return provider_binding
    web_binding = table.get(f"web:{provider}")
    if web_binding and web_binding["enabled"]:
        return web_binding
    return None


def bound_models(
    provider: str,
    eligible: Tuple[str, ...] | List[str] | None,
    key_label: str = "",
) -> Optional[Tuple[str, ...]]:
    """Return the serving model list for this provider under the current bindings.

    বাংলা (সৎ deny চুক্তি):
    - binding নেই → `eligible` অপরিবর্তিত (None মানে "কোনো overlay নেই")
    - eligible খালি নয় → binding তালিকার সাথে **intersection** (কখনো প্রশস্ত নয়);
      intersection খালি হলে () — সৎ 503, বানানো completion নয়
    - eligible None/খালি (web-slot রিলে) → binding তালিকাই cascade order
    """
    binding = resolve_binding(provider, key_label)
    if binding is None:
        return None
    bound = tuple(binding["models"])
    if eligible:
        # বাংলা: eligible-এর ক্রম রাখি (route policy-র cascade priority অটুট), শুধু
        # binding-এর বাইরের গুলো বাদ।
        allowed = set(bound)
        return tuple(model for model in eligible if model in allowed)
    return bound


def bound_default_model(provider: str, key_label: str = "") -> Optional[str]:
    binding = resolve_binding(provider, key_label)
    if binding is None:
        return None
    return binding.get("default_model") or None


# ── Live application (dashboard PUT → immediate effect) ──────────────────────

def apply_to_runtime(actor: str = "admin") -> Dict[str, Any]:
    """Push current bindings into the in-process routers (best-effort, honest report).

    বাংলা: PUT-এর পরে অপেক্ষা নয় — dual-pool router-এর active_model_name আর
    squad slot-এর preferred_model সাথে সাথে আপডেট। যেকোনো অংশ ব্যর্থ হলে
    রিপোর্টে সৎভাবে ধরা থাকে (TTL ক্যাশ সর্বোচ্চ ৫ সেকেন্ডে সমান করে দেয়)।
    """
    details: List[Dict[str, Any]] = []
    bindings = [b for b in list_bindings() if b["enabled"]]
    # 1) Dual-pool priority router: active_model_name per pool entry.
    try:
        try:
            from gateway.dual_pool_priority_router import get_dual_pool_router
        except ImportError:
            from dual_pool_priority_router import get_dual_pool_router  # type: ignore[no-redef]
        router = get_dual_pool_router()
        for entry in router._models:
            binding = resolve_binding(entry.provider)
            if binding and binding.get("default_model"):
                if entry.active_model_name != binding["default_model"]:
                    entry.active_model_name = binding["default_model"]
                    details.append({"surface": "dual_pool", "model_id": entry.model_id, "active_model": entry.active_model_name})
    except Exception as exc:  # noqa: BLE001 — partial application is fine, TTL covers the rest
        details.append({"surface": "dual_pool", "error": type(exc).__name__})
    # 2) Federation squad slots: preferred_model per matching provider pool.
    try:
        try:
            from gateway.service.pool import squad
        except ImportError:
            from service.pool import squad  # type: ignore[no-redef]
        if squad:
            for provider_name, pool in squad.pools.items():
                binding = resolve_binding(provider_name)
                if not binding:
                    continue
                bound = set(binding["models"])
                for slot in pool.slots:
                    if binding.get("default_model"):
                        slot.preferred_model = binding["default_model"]
                        slot.supported_models.add(binding["default_model"])
                        slot.unsupported_models.discard(binding["default_model"])
                    for model_name in bound:
                        slot.supported_models.add(model_name)
                        slot.unsupported_models.discard(model_name)
                details.append({"surface": "squad", "provider": provider_name, "slots": len(pool.slots)})
    except Exception as exc:  # noqa: BLE001
        details.append({"surface": "squad", "error": type(exc).__name__})
    return {"actor": actor, "bindings": len(bindings), "details": details}


def catalog_summary() -> Dict[str, Any]:
    """Provider catalog for the dashboard: defaults + env key presence (never values).

    বাংলা: "কোন key-তে কোন model চলে" প্রশ্নের এক নজরের উত্তর — প্রতি provider-এ
    env default model, কোন key env সেট করা (শুধু boolean, মান কখনো নয়), বর্তমান
    binding, আর squad-এর runtime-শেখা supported/preferred model সংখ্যা।
    """
    try:
        try:
            from gateway.service.providers.adapters import PROVIDER_CONFIGS
        except ImportError:
            from service.providers.adapters import PROVIDER_CONFIGS  # type: ignore[no-redef]
    except Exception as exc:  # noqa: BLE001
        _set_error(f"catalog: {type(exc).__name__}")
        return {}
    key_env_map: Dict[str, List[str]] = {}
    try:
        try:
            from gateway.provider_chain import _POOL_ENV as _KEY_ENV_MAP
        except ImportError:
            from provider_chain import _POOL_ENV as _KEY_ENV_MAP  # type: ignore[no-redef]
        key_env_map = {k: list(v) for k, v in _KEY_ENV_MAP.items()}
    except Exception:  # noqa: BLE001 — catalog must render even without provider_chain
        key_env_map = {}
    table = _load_all()
    web_providers: List[str] = []
    try:
        try:
            from gateway.service.providers.web_engines import WEB_ENGINES_BY_PROVIDER
        except ImportError:
            from service.providers.web_engines import WEB_ENGINES_BY_PROVIDER  # type: ignore[no-redef]
        web_providers = sorted(WEB_ENGINES_BY_PROVIDER)
    except Exception:  # noqa: BLE001
        web_providers = []
    squad_learned: Dict[str, Dict[str, Any]] = {}
    try:
        try:
            from gateway.service.pool import squad
        except ImportError:
            from service.pool import squad  # type: ignore[no-redef]
        if squad:
            for provider_name, pool in squad.pools.items():
                supported: set = set()
                preferred: List[str] = []
                for slot in pool.slots:
                    supported |= set(getattr(slot, "supported_models", ()) or ())
                    pref = getattr(slot, "preferred_model", None)
                    if pref:
                        preferred.append(pref)
                squad_learned[provider_name] = {
                    "slots": len(pool.slots),
                    "learned_supported": len(supported),
                    "preferred": sorted(set(preferred))[:5],
                }
    except Exception:  # noqa: BLE001
        squad_learned = {}
    catalog: Dict[str, Any] = {}
    all_providers = sorted(set(PROVIDER_CONFIGS) | set(web_providers))
    for provider in all_providers:
        config = PROVIDER_CONFIGS.get(provider) or {}
        env_keys = key_env_map.get(provider, [])
        key_presence = {env_name: bool(os.environ.get(env_name, "").strip()) for env_name in env_keys}
        catalog[provider] = {
            "base_url": config.get("base_url", ""),
            "env_default_model": config.get("default_model", ""),
            "web_slot": provider in web_providers,
            "key_env_vars": key_presence,
            "binding": table.get(f"provider:{provider}") or table.get(f"web:{provider}"),
            "squad": squad_learned.get(provider),
        }
    return catalog


def status_snapshot() -> Dict[str, Any]:
    """Health row for /admin/model-bindings — store backend, row count, last error."""
    table = _load_all()
    backend = "postgres" if _postgres_dsn() else "sqlite"
    return {
        "backend": backend,
        "db_path": str(db_path()) if backend == "sqlite" else "postgres",
        "bindings": len(table),
        "enabled": sum(1 for v in table.values() if v["enabled"]),
        "cache_ttl_s": _CACHE_TTL_S,
        "last_error": _LAST_ERROR,
        "path_env": _PATH_ENV,
    }
