"""admin console.

Admin sign-in, read-only console views, and the operational controls: auth verify, config,
overview, audit, security and IP blocking, swarm, the task queue, and provider management
with its priority and probe actions.

বাংলা: অ্যাডমিন কনসোল — লগইন যাচাই থেকে কিউ ও প্রোভাইডার কন্ট্রোল পর্যন্ত সব।

15 routes, moved verbatim out of frontend_compat.py (#2079).

Patched globals this module reads, resolved in admin_console.py via the facade at call time:

    _fc._not_on_this_service
    _fc.require_github_admin
"""


from __future__ import annotations

import hmac
import os
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from .seam import fc as _fc

router = APIRouter()


# ── Plan step 4 (read-only slice): provider list/probe from REAL pool state ──
# বাংলা: আগে এই তিনটি রুট honest-501 ছিল। এখন list/probe-এর জন্য pool-এর
# বাস্তব অবস্থা (slot স্বাস্থ্য/কুলডাউন/ইনজুরি) সরাসরি পড়া হয় — কোনো বানানো
# latency/health নয়, আর কোনো কী-ম্যাটেরিয়াল কখনো response-এ যায় না।
# create/priority (write ops) এখনো 501-ই থাকে।


def _live_squad():
    """Call-time pool lookup (monkeypatchable, import-cycle safe)."""
    try:
        from .. import pool as _pool
    except ImportError:  # pragma: no cover — flat deploy layout
        import pool as _pool  # type: ignore[no-redef]
    return getattr(_pool, "squad", None)


def _slot_state(slot, now: float) -> str:
    if getattr(slot, "cooldown_until", 0.0) > now:
        return "cooling_down"
    remaining = getattr(slot, "remaining_free", None)
    if remaining is not None and remaining <= 0:
        return "quota_exhausted"
    if getattr(slot, "recovering", False):
        return "recovering"
    return "healthy"


def _slot_snapshot(slot, now: float) -> dict:
    return {
        "name": getattr(slot, "name", ""),
        "state": _slot_state(slot, now),
        "recovering": bool(getattr(slot, "recovering", False)),
        "cooldown_remaining_s": max(
            0, round(float(getattr(slot, "cooldown_until", 0.0) or 0.0) - now)
        ),
        "total_calls": int(getattr(slot, "total_calls", 0) or 0),
        "total_errors": int(getattr(slot, "total_errors", 0) or 0),
        "consecutive_failures": int(getattr(slot, "consecutive_failures", 0) or 0),
        "ewma_latency_ms": round(float(getattr(slot, "ewma_latency_ms", 0.0) or 0.0), 2),
        "ewma_first_token_ms": round(float(getattr(slot, "ewma_first_token_ms", 0.0) or 0.0), 2),
        "remaining_free": getattr(slot, "remaining_free", None),
        "last_injury_reason": getattr(slot, "last_injury_reason", None),
        "last_injury_status": getattr(slot, "last_injury_status", None),
        "preferred_model": getattr(slot, "preferred_model", None),
        "models": list(getattr(slot, "discovered_models", []) or [])[:8],
    }


def _providers_snapshot(squad, *, only_provider=None, only_slot=None) -> dict:
    now = time.time()
    providers: dict = {}
    total_keys = 0
    total_healthy = 0
    pools = getattr(squad, "pools", None) or {}
    for name in sorted(pools):
        if only_provider and name != only_provider:
            continue
        pool = pools[name]
        all_slots = list(getattr(pool, "slots", []) or [])
        healthy = [s for s in all_slots if getattr(s, "is_healthy", False)]
        tested = [s.ewma_latency_ms for s in healthy if getattr(s, "ewma_latency_ms", 0) > 0]
        shown = [s for s in all_slots if not only_slot or getattr(s, "name", "") == only_slot]
        providers[name] = {
            "total": len(all_slots),
            "healthy": len(healthy),
            "cooling_down": len(all_slots) - len(healthy),
            "recovering": sum(1 for s in healthy if getattr(s, "recovering", False)),
            "avg_latency_ms": round(sum(tested) / len(tested), 2) if tested else 0.0,
            "slots": [_slot_snapshot(s, now) for s in shown],
        }
        total_keys += len(all_slots)
        total_healthy += len(healthy)
    result = {
        "providers": providers,
        "total_providers": len(providers),
        "total_keys": total_keys,
        "total_healthy_keys": total_healthy,
        "chat_ready": total_healthy > 0,
    }
    if not pools and hasattr(squad, "stats"):
        # Fallback for squad-likes without pools: aggregates only, no slots.
        stats = squad.stats() or {}
        result["providers"] = stats.get("providers", {})
        result["total_providers"] = stats.get("total_providers", 0)
        result["total_keys"] = stats.get("total_keys", 0)
        result["total_healthy_keys"] = stats.get("total_healthy_keys", 0)
        result["chat_ready"] = result["total_healthy_keys"] > 0
    return result


def _require_squad():
    squad = _live_squad()
    if squad is None:
        raise HTTPException(
            status_code=503, detail="Provider pool is not initialized on this service."
        )
    return squad


@router.post("/api/admin/auth/verify")
async def fe_admin_auth_verify(request: Request):
    body = await request.json()
    passkey = str(body.get("passkey") or "").strip()
    # বাংলা (নিরাপত্তা): আগে হার্ডকোড "admin" ও "njel.com.bd"-ও verified:true পেত — যে কেউ জানলেই পাস।
    # এখন শুধু কনফিগার করা গোপন কী, constant-time তুলনা; কিছু কনফিগার না থাকলে সৎ 503 (edge-এর মতো)।
    expected_keys = [
        k for k in (
            os.getenv("ADMIN_PASSKEY", "").strip(),
            os.getenv("SUPREMEAI_ADMIN_LOGIN_PASSWORD", "").strip(),
            os.getenv("MCP_ADMIN_KEY", "").strip(),
        ) if k
    ]
    if not expected_keys:
        raise HTTPException(status_code=503, detail="Admin access is not configured on this service.")
    verified = bool(passkey) and any(
        hmac.compare_digest(passkey.encode(), key.encode()) for key in expected_keys
    )
    return {"verified": verified, "status": "ok"}


@router.get("/api/admin/config", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_config():
    # বাংলা (plan step 4): curated non-secret config surface — enum values that
    # are safe to show, presence booleans for everything credential-shaped.
    # Secret VALUES are never returned.
    def present(name: str) -> bool:
        return bool((os.getenv(name) or "").strip())
    return {
        "source": "service-env",
        "environment": (os.getenv("ENVIRONMENT") or "").strip(),
        "router_mode": (os.getenv("ROUTER_MODE") or "soft").strip().lower(),
        "embeddings_provider": (
            os.getenv("SUPREMEAI_EMBEDDINGS_PROVIDER") or "local"
        ).strip().lower(),
        "configured": {
            "gemini_api_key": present("GEMINI_API_KEY") or present("GOOGLE_API_KEY"),
            "groq_api_key": present("GROQ_API_KEY"),
            "brain_embed_url": present("SUPREMEAI_BRAIN_EMBED_URL") or present("SUPREMEAI_CORE_URL"),
            "stealth_webhook_url": present("STEALTH_WEBHOOK_URL"),
            "admin_passkey": present("ADMIN_PASSKEY"),
            "redis_url": present("REDIS_URL"),
        },
    }


@router.get("/api/admin/overview", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_overview():
    # বাংলা (plan step 4): pool aggregates from live squad state (same snapshot
    # helper as providers list) — no invented counts.
    snapshot = _providers_snapshot(_require_squad())
    return {
        "source": "pool-state",
        "generated_at": int(time.time()),
        "total_providers": snapshot["total_providers"],
        "total_keys": snapshot["total_keys"],
        "total_healthy_keys": snapshot["total_healthy_keys"],
        "chat_ready": snapshot["chat_ready"],
        "providers": {
            name: {
                "total": p["total"],
                "healthy": p["healthy"],
                "cooling_down": p["cooling_down"],
                "recovering": p["recovering"],
                "avg_latency_ms": p["avg_latency_ms"],
            }
            for name, p in snapshot["providers"].items()
        },
    }


@router.get("/api/admin/audit", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_audit():  # আসল অডিট edge-এ (Supabase audit_logs); এখানে খালি-কিন্তু-লাইভ ছিল
    raise _fc._not_on_this_service("Admin audit log")


@router.get("/api/admin/security", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_security():
    raise _fc._not_on_this_service("Blocked-IP list")


@router.post("/api/admin/security/block-ip", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_block_ip(request: Request):  # আগে কিছু ব্লক না করেই 200 — জাল সাফল্য
    raise _fc._not_on_this_service("Blocking an IP")


@router.get("/api/admin/swarm", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_swarm():
    raise _fc._not_on_this_service("Agent swarm workers")


@router.get("/api/admin/queue", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_queue():
    raise _fc._not_on_this_service("Task queue")


@router.delete("/api/admin/queue/completed", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_queue_clear():
    raise _fc._not_on_this_service("Clearing completed queue jobs")


@router.post("/api/admin/queue/flush-dlq", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_queue_flush():
    raise _fc._not_on_this_service("Flushing the dead-letter queue")


@router.get("/api/admin/providers", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_providers():
    # বাংলা (plan step 4): বাস্তব pool state — কী-ম্যাটেরিয়াল ছাড়া slot তালিকা।
    return {"source": "pool-state", **_providers_snapshot(_require_squad())}


@router.post("/api/admin/providers", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_providers_create(request: Request):
    raise _fc._not_on_this_service("Creating providers")


@router.post("/api/admin/providers/priority", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_providers_priority(request: Request):
    raise _fc._not_on_this_service("Provider priority")


@router.post("/api/admin/providers/probe", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_providers_probe(request: Request):
    # বাংলা (plan step 4): pool-state probe — নেটওয়ার্ক কল নয়, slot-এর বাস্তব
    # eligibility (healthy/recovering/cooling/quota) + শেষ ইনজুরি কারণ। আগে
    # কিছু প্রোব না করেই বানানো latency (42/55/28/85ms) দিত।
    try:
        body = await request.json()
    except ValueError:  # empty/non-JSON body — probe defaults to all pools
        body = {}
    if not isinstance(body, dict):
        body = {}
    provider = str(body.get("provider") or "").strip() or None
    slot_name = str(body.get("slot") or body.get("slot_name") or "").strip() or None
    squad = _require_squad()
    pools = getattr(squad, "pools", None) or {}
    if provider is not None and provider not in pools:
        raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")
    if provider is not None and slot_name is not None:
        names = {getattr(s, "name", "") for s in (getattr(pools[provider], "slots", []) or [])}
        if slot_name not in names:
            raise HTTPException(
                status_code=404, detail=f"Unknown slot '{slot_name}' for provider '{provider}'"
            )
    snapshot = _providers_snapshot(squad, only_provider=provider, only_slot=slot_name)
    return {
        "mode": "pool-state",
        "probed_at": int(time.time()),
        **snapshot,
    }


@router.post("/api/admin/providers/probe-all", dependencies=[Depends(_fc.require_github_admin)])
async def fe_admin_providers_probe_all():
    snapshot = _providers_snapshot(_require_squad())
    return {"mode": "pool-state", "probed_at": int(time.time()), **snapshot}
