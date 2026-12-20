"""SSOT for `/release` deployment-identity across every service surface.

বাংলা মন্তব্য (issues #1050, #1060, #1046-র রুট-ফিক্স): আগে `/release` এন্ডপয়েন্ট
৪টি মডিউলে আলাদা করে লেখা ছিল — কমিট-env-কী-র ক্রম প্রতিটিতে ভিন্ন (একই পরিবেশে
ভিন্ন SHA!), gateway-র `started_at` প্রতি-কলে `now()` ফেরাত (রিস্টার্ট/আপটাইম
শনাক্ত অসম্ভব), আর `frontend_compat`-এ জাল হার্ডকোড SHA-ফলব্যাক ("619bad0")
মিথ্যা provenance রিপোর্ট করত। এখন সব সারফেস এই এক মডিউল থেকে চলে:
এক কী-ক্রম, এক কমিট-রেজোলিউশন, প্রসেস-স্টার্ট প্রসেসপ্রতি একবারই ধরা।
"""
from __future__ import annotations

import os
import time
from typing import Any

# বাংলা মন্তব্য (#1060): প্রসেস-শুরুর সময় একবারই ধরা হয় — প্রতি কলে now() নয়।
# মডিউল-ইমপোর্ট প্রসেস-বুটেই ঘটে, তাই এটিই সৎ "started_at"।
_PROCESS_STARTED_AT = time.time()

# বাংলা মন্তব্য (#1050): একীভূত কমিট-সোর্স ক্রম — আগে প্রতিটি মডিউলে ভিন্ন ছিল
# (যেমন worker-এ SUPREME_COMMIT_SHA, health_routes-এ APP_COMMIT — এখন সবগুলো
# নির্ধারিত ক্রমে পরীক্ষিত, তাই কোনো সারফেস ভিন্ন SHA রিপোর্ট করতে পারে না)।
COMMIT_ENV_KEYS = (
    "RENDER_GIT_COMMIT",
    "GIT_COMMIT",
    "GITHUB_SHA",
    "COMMIT_SHA",
    "SUPREME_COMMIT_SHA",
    "APP_COMMIT",
)


def resolve_commit() -> str:
    """Deployment commit SHA — সৎ ফলব্যাক (#1046): অজানা হলে খালি স্ট্রিং,
    জাল SHA কখনো নয়। ভুয়া-দেখতে ফলব্যাক তদন্তকারীকে ভুল পথে নেয়।"""
    for key in COMMIT_ENV_KEYS:
        value = os.getenv(key, "").strip()
        if value and value.lower() != "unknown":
            return value
    return ""


def _first_env(keys: tuple[str, ...], default: str) -> str:
    for key in keys:
        value = os.getenv(key, "").strip()
        if value:
            return value
    return default


def build_release_payload(
    service: str | None = None,
    environment: str | None = None,
    role: str | None = None,
    capabilities: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Canonical `/release` payload — সব সারফেসে হুবহু এক কী-ক্রম
    (service → environment → commit → build_id → started_at → ঐচ্ছিক)।

    HTTP 200 একা মানে শুধু PROCESS_ALIVE; এই payload দিয়ে বাহ্যিক ভেরিফায়ার
    (Render attestation, MCP Tower) VERIFIED বনাম STALE/UNKNOWN আলাদা করে।
    কোনো সিক্রেট এখানে আসে না।
    """
    payload: dict[str, Any] = {
        "service": service
        or _first_env(("RENDER_SERVICE_NAME", "SUPREMEAI_SERVICE_NAME", "SERVICE_NAME"), "supremeai"),
        "environment": environment
        or _first_env(("RENDER_ENV", "ENV", "SUPREMEAI_ENV"), "production"),
        "commit": resolve_commit(),
        "build_id": _first_env(("RENDER_DEPLOY_ID", "RENDER_INSTANCE_ID", "BUILD_ID"), ""),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(_PROCESS_STARTED_AT)),
    }
    if role is not None:
        payload["role"] = role
    if capabilities is not None:
        payload["capabilities"] = capabilities
    return payload
