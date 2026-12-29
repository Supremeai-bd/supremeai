"""key_type_policy.py — typed client-key catalog + honest model enforcement (#2596 E2).

বাংলা: `SUPREMEAI_API_KEY`-ই একমাত্র client credential (#2566), কিন্তু সব key-এর
কাজ এক নয়। এই মডিউল key-**type**-এর SSOT পড়ে (`config/api_key_types.json`:
unified / vision / task-coding / task-chat / task-audit-lowtoken / train) এবং
serving-এ তিনটা সিদ্ধান্ত দেয়:

1. **Model permission (chat)** — typed key-এর request শুধু তার type-এর
   `models` তালিকার virtual model-এ যেতে পারে; বাইরে হলে সৎ 403 (কোনো
   fake completion নয় — #2566 honest-deny doctrine)।
2. **Model visibility (/v1/models)** — typed key তালিকায় শুধু নিজের model
   দেখে; untyped key/session আগের মতোই পুরো তালিকা।
3. **Default budget** — type-এ rate_limit থাকলে সেটাই key-এর ডিফল্ট
   (routing_policy-র স্পষ্ট `rate_limit` সবসময় জেতে)।

নিরাপত্তা চুক্তি:
- **Never-widen** — এই মডিউল শুধু সংকুচিত করে; কোনো পথে scope/model যোগ
  করে না। Untyped record → পুরোপুরি pass-through (আজকের আচরণ অপরিবর্তিত)।
- **Fail-honest** — record-এ key_type আছে কিন্তু ক্যাটালগ পড়া যাচ্ছে না → 503
  (configuration ভাঙা মানে সৎ ব্যর্থতা, নীরব অনুমতি নয়)।
- **Fail-open শুধু এনফোর্সমেন্ট-বাইরে** — ক্যাটালগ নেই এমন type-এর চেক করার
  অংশে কোনো exception রিকোয়েস্ট ভাঙবে না না... না, এখানে ঠিক উল্টো: typed
  path-এ যেকোনো অনাকাঙ্ক্ষিত ত্রুটি 503-ই দেয় — deny-কে ভুলে allow হওয়া
  নিরাপত্তা-ব্যর্থতা।

Pure stdlib (json/os/pathlib) — config.py ও chat উভয় পথ একই লোডার ব্যবহার
করে (single-path SSOT), import cycle নেই।
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional

logger = logging.getLogger("supremeai.key_type_policy")

CATALOG_ENV = "SUPREMEAI_API_KEY_TYPES_PATH"
_SCHEMA_VERSION = "gateway-key-types/1"
_VALID_LANES = frozenset({"serving", "train"})
_VALID_SCOPES = frozenset({"chat", "models"})

_CATALOG: Optional[Dict[str, Dict[str, Any]]] = None
_CATALOG_AT: float = 0.0
_CATALOG_MTIME: float = -1.0
_LOAD_ERROR = ""


def _catalog_path() -> Path:
    """Catalog location; env override wins (same convention as routing policy)."""
    raw = os.getenv(CATALOG_ENV, "").strip()
    if raw:
        return Path(raw)
    # config/api_key_types.json — this file lives at gateway/config/api_key_types.json
    return Path(__file__).resolve().parent.parent / "config" / "api_key_types.json"


def _validate_entry(name: str, entry: Any) -> Dict[str, Any]:
    """Fail-closed validation of one catalog type (unknown field = error)."""
    if not isinstance(entry, dict):
        raise ValueError(f"key type {name!r} must be an object")
    allowed = {"description", "description_bn", "lane", "scopes", "models", "rate_limit"}
    unknown = set(entry) - allowed
    if unknown:
        raise ValueError(f"key type {name!r} has unknown fields: {sorted(unknown)}")
    lane = entry.get("lane", "serving")
    if lane not in _VALID_LANES:
        raise ValueError(f"key type {name!r}: lane must be one of {sorted(_VALID_LANES)}")
    scopes = entry.get("scopes")
    if not isinstance(scopes, list) or not scopes or not all(isinstance(s, str) for s in scopes):
        raise ValueError(f"key type {name!r}: scopes must be a non-empty string list")
    if set(scopes) - _VALID_SCOPES:
        raise ValueError(f"key type {name!r}: scopes must be a subset of {sorted(_VALID_SCOPES)}")
    models = entry.get("models", [])
    if not isinstance(models, list) or not all(isinstance(m, str) and m.strip() for m in models):
        raise ValueError(f"key type {name!r}: models must be a list of model slugs")
    if len(set(models)) != len(models):
        raise ValueError(f"key type {name!r}: models contains duplicates")
    if not models and lane != "train":
        # বাংলা: শুধু train-lane key-এর models খালি হতে পারে (সে serving-ই করে না)।
        raise ValueError(f"key type {name!r}: serving lane needs at least one model")
    rate_limit = entry.get("rate_limit")
    if rate_limit is not None:
        if not isinstance(rate_limit, dict) or set(rate_limit) - {"max_requests", "window_seconds"} or not rate_limit:
            raise ValueError(f"key type {name!r}: rate_limit takes max_requests and/or window_seconds")
        for field in ("max_requests", "window_seconds"):
            value = rate_limit.get(field)
            if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value <= 0):
                raise ValueError(f"key type {name!r}: rate_limit.{field} must be a positive integer")
    return {
        "name": name,
        "description": str(entry.get("description") or ""),
        "description_bn": str(entry.get("description_bn") or ""),
        "lane": lane,
        "scopes": tuple(scopes),
        "models": tuple(m.strip() for m in models),
        "rate_limit": dict(rate_limit) if rate_limit else None,
    }


def load_catalog(*, force: bool = False) -> Dict[str, Dict[str, Any]]:
    """Parsed catalog (cached by mtime; raises ValueError on corrupt catalog).

    বাংলা: mtime-cache — mint টুল ও serving একই প্রসেসে টানা কয়েকবার পড়লেও
    ফাইল বদলালে সাথে সাথে নতুন মান দেখে (admin dashboard-এর TTL-5s চুক্তির
    সাথে সামঞ্জস্যপূর্ণ)।
    """
    global _CATALOG, _CATALOG_AT, _CATALOG_MTIME, _LOAD_ERROR
    path = _catalog_path()
    try:
        mtime = path.stat().st_mtime
    except OSError as exc:
        _LOAD_ERROR = f"catalog missing: {path}"
        raise ValueError(f"key-type catalog not found at {path}") from exc
    if _CATALOG is not None and not force and mtime == _CATALOG_MTIME:
        return _CATALOG
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("catalog must be a JSON object")
        if raw.get("schema_version") != _SCHEMA_VERSION:
            raise ValueError(f"schema_version must be exactly '{_SCHEMA_VERSION}'")
        types_raw = raw.get("types")
        if not isinstance(types_raw, dict) or not types_raw:
            raise ValueError("types: non-empty object required")
        catalog = {name: _validate_entry(name, entry) for name, entry in types_raw.items()}
    except (json.JSONDecodeError, ValueError) as exc:
        _LOAD_ERROR = f"catalog corrupt: {exc}"
        raise
    _CATALOG = catalog
    _CATALOG_MTIME = mtime
    _CATALOG_AT = 0.0
    _LOAD_ERROR = ""
    return _CATALOG


def last_error() -> str:
    return _LOAD_ERROR


def catalog_types() -> List[str]:
    """Sorted type names (for --list-types and admin UI)."""
    return sorted(load_catalog())


def type_entry(name: str) -> Optional[Dict[str, Any]]:
    """One validated type entry; unknown name → None (caller decides honesty)."""
    try:
        return load_catalog().get(str(name or "").strip())
    except ValueError:
        return None


def record_key_type(record: Any) -> Optional[str]:
    """Extract the typed key's key_type from an api_key_auth record (best-effort)."""
    if isinstance(record, dict):
        key_type = record.get("key_type")
        return str(key_type).strip() if isinstance(key_type, str) and key_type.strip() else None
    if record is not None:
        # বাংলা: gateway/main.py-র static pool record (ApiKeyRecord dataclass)।
        key_type = getattr(record, "key_type", None)
        return str(key_type).strip() if isinstance(key_type, str) and key_type.strip() else None
    return None


def _typed_record_of_request(request: Any) -> Optional[Any]:
    """The serving-path key record for THIS request, from either auth surface.

    বাংলা: দুই অ্যাপ-পথ আছে — service/app.py (HMAC managed key → api_key_auth
    dict) এবং gateway/main.py (static pool key → key_record ApiKeyRecord)।
    enforcement দুই জায়গাতেই একই চুক্তি দেয়।
    """
    state = getattr(request, "state", None)
    if state is None:
        return None
    record = getattr(state, "api_key_auth", None)
    if record is None:
        record = getattr(state, "key_record", None)
    return record


def allowed_models_for(record: Any) -> Optional[FrozenSet[str]]:
    """Allowed virtual models for a record; None = untyped (unchanged behaviour).

    বাংলা: train-type-এর models খালি — ফল frozenset() অর্থাৎ "কোনো model-ই
    নয়" (সৎ deny), None নয় (pass-through)।
    """
    key_type = record_key_type(record)
    if key_type is None:
        return None
    entry = type_entry(key_type)
    if entry is None:
        # বাংলা: record জানে-বলে এমন type ক্যাটালগে নেই — সৎ deny-ই নিরাপদ;
        # pass-through হলে unknown type-এর অর্থ হতো "সব model" যা কখনো চুক্তি নয়।
        return frozenset()
    return frozenset(entry["models"])


def enforce_model_permission(request: Any, body: dict) -> None:
    """Honest deny for typed keys requesting a model outside their type.

    Raises:
        HTTPException 403 — typed key vs. out-of-type model (honest deny).
        HTTPException 503 — catalog configured but unreadable (config broken).

    Pass-through (no raise): untyped keys, sessions, guests, tool-loop iterations
    (inner loop re-uses an already-admitted request), and requests whose body
    carries no model (the router's default lane decides then — the same typed
    record is re-checked when a concrete model is chosen... and the default
    model of each type is inside its own list by construction).
    """
    try:
        from fastapi import HTTPException  # local import: stdlib-only module otherwise
    except ImportError:  # pragma: no cover — gateway always ships fastapi
        return
    record = _typed_record_of_request(request)
    key_type = record_key_type(record)
    if key_type is None:
        return
    if isinstance(body, dict) and body.get("_tool_iteration"):
        return
    entry = None
    try:
        # বাংলা: type_entry ValueError চেপে দেয় বলে ক্যাটালগ সরাসরি পড়ি — ভাঙা
        # ক্যাটালগ আলাদা করে সৎ 503 পায় (config broken ≠ অজানা type ≠ 403)।
        catalog = load_catalog()
        entry = catalog.get(key_type)
    except ValueError as exc:
        # বাংলা (CWE-209 guard #1840): আসল exception শুধু লগে — response body-তে
        # ফিক্সড literal (exception টেক্সট লিক করলে guard লাল করে)।
        logger.warning(
            "key_type_policy: catalog load failed for typed key %r: %s", key_type, exc
        )
        raise HTTPException(
            status_code=503,
            detail=f"Key-type catalog unavailable; typed key {key_type!r} cannot be authorized",
        ) from None
    if entry is None:
        raise HTTPException(
            status_code=403,
            detail=f"Unknown key type {key_type!r} — deny (mint a catalog type: see apps/gateway/config/api_key_types.json)",
        )
    requested = str((body or {}).get("model") or "").strip()
    if not requested:
        return  # router default lane; the type's own default stays inside its list
    allowed = frozenset(entry["models"])
    if requested in allowed:
        return
    raise HTTPException(
        status_code=403,
        detail=(
            f"Key type '{key_type}' does not include model '{requested}' "
            f"(allowed: {', '.join(sorted(allowed)) or 'none — training-lane key'})"
        ),
    )


def filter_models_list(record: Any, models: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """/v1/models view for a typed record; untyped records keep the full list."""
    allowed = allowed_models_for(record)
    if allowed is None:
        return models
    return [m for m in models if str(m.get("id")) in allowed]


def default_rate_limit(key_type: Optional[str]) -> Optional[Dict[str, int]]:
    """Type-default budget (used when the key entry has no explicit rate_limit)."""
    if not key_type:
        return None
    entry = type_entry(key_type)
    if not entry or not entry.get("rate_limit"):
        return None
    return dict(entry["rate_limit"])


def admin_summary() -> Dict[str, Any]:
    """Catalog view for the admin dashboard (GET /admin/model-bindings → key_types)."""
    try:
        catalog = load_catalog()
    except ValueError:
        logger.warning("key_type_policy: catalog invalid during admin_summary")
        return {"error": "key_type_catalog_invalid", "types": {}}
    return {
        "types": {
            name: {
                "lane": entry["lane"],
                "scopes": list(entry["scopes"]),
                "models": list(entry["models"]),
                "model_count": len(entry["models"]),
                "rate_limit": entry["rate_limit"],
                "description_bn": entry["description_bn"] or entry["description"],
            }
            for name, entry in sorted(catalog.items())
        }
    }
