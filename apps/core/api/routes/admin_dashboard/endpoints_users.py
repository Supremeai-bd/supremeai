"""User management + tenant usage endpoints
(GET/POST /admin-api/users, DELETE /admin-api/users/{username},
POST /admin-api/tenants/{tenant_id}/reset)."""

import sys as _sys

from core.monitoring.logging_config import logger
from fastapi import HTTPException

from ._router import router


def load_users():
    return _sys.modules['core.api.routes.admin_dashboard'].load_users()

def save_users(users):
    return _sys.modules['core.api.routes.admin_dashboard'].save_users(users)
from ._models import UserUpdate


@router.get("/users")
def get_users():
    return load_users()


@router.post("/users")
def create_user(user: UserUpdate):
    users = load_users()
    for u in users:
        if u["username"] == user.username:
            u["role"] = user.role
            u["permissions"] = user.permissions
            save_users(users)
            return {"status": "success", "message": f"User {user.username} updated"}

    users.append({"username": user.username, "role": user.role, "permissions": user.permissions})
    save_users(users)
    return {"status": "success", "message": f"User {user.username} created"}


@router.delete("/users/{username}")
def delete_user(username: str):
    users = load_users()
    new_users = [u for u in users if u["username"] != username]
    if len(new_users) == len(users):
        raise HTTPException(status_code=404, detail="User not found")
    save_users(new_users)
    return {"status": "success", "message": f"User {username} deleted"}


@router.post("/tenants/{tenant_id}/reset")
async def reset_tenant_usage_bridge(tenant_id: str):
    """Reset today's request/token counters for a tenant.

    বাংলা (#1415): admin-honesty চুক্তি — success শুধুই আসল তিন কাউন্টার-কি
    delete সফল হলে। আগের আচরণ: backend unconfigured বা delete-exception
    swallow-ও ``{"status": "success"}`` ফেরত দিত (fabricated success — authorized
    admin-কে দেখানো outcome সত্য নয়)। এখন প্রতিটি ব্যর্থতা-শাখায় explicit
    non-success (HTTP 503):

    * ``core.services`` import-ব্যর্থতা → 503 (usage backend নেই)
    * ``redis_queue`` অনুপস্থিত/unconfigured → 503 (reset করা হয়নি)
    * delete-ব্যর্থতা → 503 + error-লগ (partial state পর্যবেক্ষণযোগ্য)

    Partial-reset semantics: কি-delete নিজে idempotent — আংশিক delete-এর পরে
    503 পেলে কলার একই অনুরোধ নিরাপদে retry করতে পারে (একই idempotent delete
    পুনরাবৃত্তি হয়; কোনো rollback প্রয়োজন নেই — delete-করা কি পুনরায় delete
    করলে অবস্থা অপরিবর্তিত থাকে)।
    """
    import time

    try:
        import core.services as app_mod
    except Exception as e:
        logger.error(f"Tenant usage reset unavailable ({tenant_id}): core.services import failed: {e}")
        raise HTTPException(status_code=503, detail="Usage backend unavailable; reset not performed")

    q = getattr(app_mod, "redis_queue", None)
    if q is None or not getattr(q, "configured", False):
        logger.error(f"Tenant usage reset unavailable ({tenant_id}): redis_queue not configured")
        raise HTTPException(status_code=503, detail="Usage backend (redis_queue) not configured; reset not performed")

    now = int(time.time())
    try:
        q.delete(f"rate:{tenant_id}:{now // 86400}:rpd")
        q.delete(f"rate:{tenant_id}:tokens")
        q.delete(f"rate:{tenant_id}:cost")
    except Exception as e:
        # বাংলা (#1415): ব্যর্থতা swallow নয় — পর্যবেক্ষণযোগ্য error-লগ + 503;
        # কলার retry করতে পারে (কি-delete idempotent — উপরের docstring দেখুন)।
        logger.error(f"Tenant usage reset failed for {tenant_id}: {e}")
        raise HTTPException(status_code=503, detail="Usage reset failed; backend delete error")
    return {"status": "success", "message": f"Tenant {tenant_id} usage reset"}
