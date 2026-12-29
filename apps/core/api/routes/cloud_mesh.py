"""Cloud-mesh admin endpoints: kill-switch, DEFCON, cache purge, key rotation.

বাংলা (২০২৬-১২-২৯ audit P0 ফিক্স): আগে এই ফাইলের সব endpoint ছিল stub —
শুধু log করে ``{"status": "success"}`` ফেরত দিত (kill-switch-এর ক্ষেত্রে
কমেন্টেই স্বীকার করা ছিল "Integration logic … goes here")। এখন:
  - kill-switch / restore: ``core.brain.cloud_kill_switch`` store-এ flag
    বসায়/সরায়; ``ParallelCloudRouter`` killed provider বাছাই থেকে বাদ
    দেয়, আর core chat entry (``stream_chat_sse``) global kill / DEFCON 1
    দেখলে 503 দেয়। Global-এর জন্য target_node ``*`` বা ``all`` পাঠান।
  - status: বর্তমান kill অবস্থা + DEFCON level সৎভাবে জানায় (কোনো network
    probe ছাড়া — ParallelCloudRouter instance বানানো হয় না)।
  - defcon: level store করে; 1 হলে maintenance mode (chat 503)।
  - purge-cache: IntelligentCache-এর আসল ``invalidate("*")`` — কয়টা entry
    গেল সেটা ফেরত দেয়; ব্যর্থ হলে 503 (ভুয়া success নয়)।
  - rotate-keys: provider key-pool-এর cooldown/escalation মুছে cursor
    reset করে। সিক্রেট নিজে বদলায় না — সেটা env/secrets-manager-এর কাজ,
    response-এ সেটা স্পষ্ট লেখা থাকে।
"""

from __future__ import annotations

import time

from core.brain import cloud_kill_switch
from core.monitoring.logging_config import logger
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from api.dependencies import get_current_admin

router = APIRouter(
    prefix="/api/admin/cloud-mesh",
    tags=["cloud-mesh"],
    dependencies=[Depends(get_current_admin)],
)


class CloudNodeTarget(BaseModel):
    target_node: str


class DefconPayload(BaseModel):
    level: int
    reason: str


def _provider_snapshot() -> dict[str, dict]:
    """ParallelCloudRouter instance না বানিয়েই (network/Redis side-effect
    ছাড়া) provider তালিকা + kill অবস্থা।"""
    from core.brain.parallel_cloud_router import ParallelCloudRouter

    snapshot: dict[str, dict] = {}
    global_killed = cloud_kill_switch.is_global_killed()
    for name, config in ParallelCloudRouter.PROVIDERS.items():
        killed = global_killed or cloud_kill_switch.is_killed(name)
        snapshot[name] = {
            "killed": killed,
            "weight": config.get("weight"),
            "effective_weight": 0.0 if killed else config.get("weight"),
        }
    return snapshot


# 1. Kill Switch
@router.post("/kill-switch")
async def kill_switch(payload: CloudNodeTarget):
    """
    টার্গেট node-এর traffic কার্যকরভাবে 0 করে: store-এ persistent kill flag
    বসে, ParallelCloudRouter ওই provider বাছাই থেকে বাদ দেয় (effective
    weight 0)। target_node ``*``/``all`` হলে global kill — core chat
    entry-ও তখন 503 দেবে। Restore: POST /kill-switch/restore।
    """
    node = (payload.target_node or "").strip()
    if not node:
        raise HTTPException(status_code=400, detail="target_node খালি — kill করার node দিন")
    result = cloud_kill_switch.set_killed(node)
    logger.critical(
        "Executing KILL SWITCH for node: %s (persisted=%s)",
        result["node"],
        result["persisted"],
    )
    return {
        "status": "success",
        "action": "kill_switch",
        "node": result["node"],
        "killed": True,
        "global_killed": result["global_killed"],
        "effective_weight": 0.0,
        "traffic_allocation_pct": 0,
        "persisted_to_shared_backend": result["persisted"],
        "message": (
            f"Traffic to {result['node']} is now 0% (kill flag store-এ বসানো হয়েছে; "
            "restore করতে POST /api/admin/cloud-mesh/kill-switch/restore ডাকুন)"
        ),
        "timestamp": time.time(),
    }


@router.post("/kill-switch/restore")
async def restore_kill_switch(payload: CloudNodeTarget):
    """Node-এর kill flag সরায়। ``SUPREMEAI_KILLED_NODES`` env-পিন করা
    node হলে env যতদিন থাকবে ততদিন killed-ই থাকবে (``env_pinned: true``)।"""
    node = (payload.target_node or "").strip()
    if not node:
        raise HTTPException(status_code=400, detail="target_node খালি")
    result = cloud_kill_switch.clear_killed(node)
    logger.warning(
        "KILL SWITCH restore node=%s killed=%s env_pinned=%s",
        result["node"],
        result["killed"],
        result["env_pinned"],
    )
    return {
        "status": "success",
        "action": "kill_switch_restore",
        **result,
        "killed_nodes": cloud_kill_switch.list_killed(),
        "timestamp": time.time(),
    }


@router.get("/kill-switch/status")
async def kill_switch_status():
    """বর্তমান kill অবস্থা — কে killed, কে env-পিন, DEFCON কত, কোন backend।"""
    return {
        "status": "success",
        "killed_nodes": cloud_kill_switch.list_killed(),
        "global_killed": cloud_kill_switch.is_global_killed(),
        "env_killed_nodes": sorted(cloud_kill_switch.env_killed_nodes()),
        "defcon_level": cloud_kill_switch.get_defcon(),
        "maintenance_mode": cloud_kill_switch.maintenance_mode(),
        "persisted_to_shared_backend": cloud_kill_switch.backend_persistent(),
        "providers": _provider_snapshot(),
        "timestamp": time.time(),
    }


# 2. DEFCON
@router.post("/defcon")
async def set_defcon(payload: DefconPayload):
    """
    DEFCON level 1–5 store করে। Level 1 = maintenance mode: core chat
    entry তখন 503 দেয় (admin ছাড়া কার্যকরভাবে সব traffic বন্ধের সমতুল্য
    core-দিকের brake)। স্বাভাবিক অবস্থায় ফিরতে level 5 পাঠান।
    """
    if payload.level not in [1, 2, 3, 4, 5]:
        raise HTTPException(status_code=400, detail="Invalid DEFCON level. Must be 1-5.")

    result = cloud_kill_switch.set_defcon(payload.level)
    logger.warning(
        "Setting system to DEFCON %s. Reason: %s", payload.level, payload.reason
    )
    return {
        "status": "success",
        "action": "defcon_update",
        **result,
        "reason": payload.reason,
        "message": (
            "DEFCON 1: maintenance mode চালু — core chat 503 দেবে"
            if payload.level == 1
            else f"System updated to DEFCON {payload.level}."
        ),
        "timestamp": time.time(),
    }


# 3. Purge Cache
@router.post("/purge-cache")
async def purge_cache():
    """
    IntelligentCache-এর সব entry আসলেই invalidate করে (local + Redis tier)।
    কয়টা entry গেল সেটা ফেরত দেয়; cache layer ব্যর্থ হলে 503 — ভুয়া
    success আর নয়।
    """
    logger.info("Initiating global semantic cache purge...")
    try:
        from core.cache.intelligent_cache import get_cache

        purged = get_cache().invalidate("*")
    except Exception as exc:
        logger.error("Cache purge ব্যর্থ: %s", exc)
        raise HTTPException(
            status_code=503, detail=f"Cache purge ব্যর্থ — cache layer অপ্রাপ্য: {exc}"
        ) from exc
    return {
        "status": "success",
        "action": "purge_cache",
        "purged_entries": purged,
        "message": f"Global semantic cache purged ({purged} entries invalidated).",
        "timestamp": time.time(),
    }


# 4. Rotate Keys
@router.post("/rotate-keys")
async def rotate_keys(payload: CloudNodeTarget):
    """
    Provider key-pool-এর cooldown + auth-failure escalation মুছে rotation
    cursor reset করে, যাতে পরের call গুলো fresh rotation থেকে শুরু করে।

    সীমাবদ্ধতা (সৎ বিজ্ঞাপন): এই endpoint সিক্রেট বদলায় না — আসল key
    বদলাতে হলে env/secrets-manager-এ নতুন key বসিয়ে deploy/restart করতে
    হবে; তারপর এই endpoint ডাকলে পুরনো cooldown নতুন key-কে আটকাবে না।
    """
    provider = (payload.target_node or "").strip().lower()
    if not provider:
        raise HTTPException(status_code=400, detail="target_node (provider) খালি")
    logger.info("Rotating keys (pool reset) for provider: %s", provider)
    from core.llm.llm_gateway.registry import _provider_key_pool

    reset = await _provider_key_pool.reset_provider_cooldowns(provider)
    return {
        "status": "success",
        "action": "rotate_keys",
        "provider": provider,
        **reset,
        "secrets_rotated": False,
        "message": (
            f"Provider '{provider}'-এর key-pool cooldown মুছে cursor reset হয়েছে "
            f"({reset['cooldowns_cleared']} cooldown, {reset['auth_failures_cleared']} auth-failure cleared)। "
            "আসল সিক্রেট এই endpoint বদলায় না — নতুন key env/secrets-manager থেকে বসান।"
        ),
        "timestamp": time.time(),
    }
