"""Safe re-exports of API routers."""

from __future__ import annotations

import importlib
from typing import Any

from core.monitoring.logging_config import logger

_safe_imports: dict[str, Any] = {}

# (exported_var_name, relative_module_name, attribute_name)
_ROUTER_DEFINITIONS: list[tuple[str, str, str]] = [
    ("approval_manager_router", ".approval_manager", "router"),
    ("admin_dashboard_router", ".admin_dashboard", "router"),
    ("agent_router", ".agent_tasks", "agent_router"),
    ("auth_router", ".auth", "router"),
    ("async_task_router", ".async_task_router", "router"),
    ("cdc_router", ".cdc_webhooks", "router"),
    ("browser_router", ".browser", "router"),
    # B2 (#2074): the `.codeflow` re-export shim was deleted — the canonical
    # module is `code_dependency_graph` (same router object).
    ("codeflow_router", ".code_dependency_graph", "router"),
    ("feedback_router", ".feedback", "router"),
    ("knowledge_router", ".knowledge", "router"),
    ("marketplace_router", ".marketplace_endpoints", "router"),
    ("media_router", ".media", "router"),
    ("memory_router", ".memory", "router"),
    ("metrics_router", ".metrics", "router"),
    # B2 (#2074): `.site_actions` shim deleted — canonical browser_action_registry.
    ("site_actions_router", ".browser_action_registry", "router"),
    ("llm_gateway_router", ".llm_gateway_routes", "router"),
    ("simulator_router", ".simulator", "router"),
    ("stream_router", ".stream", "router"),
    ("task_router", ".task", "router"),
    ("email_router", ".email", "router"),
    ("github_router", ".github", "router"),
    ("gitlab_router", ".gitlab", "router"),
    ("internal_router", ".internal", "router"),
    ("config_router", ".config_routes", "router"),
    ("sso_router", ".sso", "router"),
    ("repos_router", ".repos", "router"),
    ("tools_ops_router", ".tools_ops", "router"),
    ("voice_router", ".voice", "router"),
    ("onboarding_router", ".onboarding", "router"),
    ("tools_registry_router", ".tools_registry", "router"),
    ("preferences_router", ".preferences", "router"),
    ("usage_metrics_router", ".usage_metrics", "router"),
    ("agents_router", ".agents", "router"),
    ("payments_router", ".payments", "router"),
    ("markdown_router", ".markdown", "router"),
    ("api_keys_router", ".api_keys", "router"),
    ("graph_router", ".graph", "router"),
    ("ci_webhooks_router", ".ci_webhooks", "router"),
    ("websocket_voice_router", ".websocket_voice", "router"),
    ("integrations_router", ".integrations", "router"),
    ("internet_monitor_router", ".internet_monitor", "router"),
    ("service_topology_router", ".service_topology", "router"),
    ("zero_cost_router", ".zero_cost", "router"),
    ("artifacts_router", ".artifacts", "router"),
    ("chat_router", ".chat", "router"),
    ("sse_router", ".stream_chat_sse", "router"),
    ("crawler_admin_router", ".crawler_admin", "router"),
]

# বাংলা (অডিট ২০২৬-১২-০৯, P0-৩ স্তর ১): আগে ব্যর্থ import-এ শুধু WARNING + নীরব
# `None` হত। `None` router-কে `register_router`-এর `import`-পরবর্তী `getattr`
# "router নেই" হিসেবে দেখে, ফলে ফেইলরটি `_registration_report`-এ ঠিকই জমা হত —
# কিন্তু `/health`-এর `router_drops` **এই স্তরটি দেখত না** (সেটি কেবল মাউন্ট-লগ
# পড়ে)। অর্থাৎ একটি রাউটার import-এ ভাঙলে ওয়ার্নিং লগ ছাড়া আর কোথাও দেখা যেত না।
# এখন প্রতিটি ব্যর্থতা `_import_failures`-এ জমা হয় এবং `import_failures()` দিয়ে
# `/health`-এ প্রকাশ পায় — এটাই হবে দ্বিতীয়, স্বতন্ত্র সংকেত।
_import_failures: list[dict[str, str]] = []

for _var_name, _mod_path, _attr_name in _ROUTER_DEFINITIONS:
    try:
        _mod = importlib.import_module(_mod_path, package=__name__)
        _router_obj = getattr(_mod, _attr_name, None)
        globals()[_var_name] = _router_obj
        if _router_obj is not None:
            _safe_imports[_var_name] = _router_obj
        else:
            _import_failures.append(
                {
                    "router": _var_name,
                    "module": _mod_path,
                    "error_type": "AttributeError",
                    "message": f"module has no '{_attr_name}'",
                }
            )
    except Exception as _exc:
        # বাংলা: WARNING থাকল, কিন্তু এখন তালিকায়ও নাম লেখা হয় — লগ হারিয়ে গেলেও
        # (Render-এ লগ রিটেনশন সীমিত) সত্যিটি API-তে থাকে।
        logger.warning(f"Router import failed for {_var_name}: {_exc}")
        _import_failures.append(
            {
                "router": _var_name,
                "module": _mod_path,
                "error_type": type(_exc).__name__,
                "message": str(_exc)[:300],
            }
        )
        globals()[_var_name] = None


def import_failures() -> list[dict[str, str]]:
    """import-স্তরে ব্যর্থ রাউটারের তালিকা (মাউন্ট-স্তরের ড্রপ থেকে আলাদা)।"""
    return list(_import_failures)


# STABILIZE FIX: swarm.py was deleted during Phase 1 Router Consolidation.
# এই `swarm_router = None` **কোনো backward-compatibility দেয় না** — অডিট
# ২০২৬-১২-০৯: রেপোতে এর কোনো consumer নেই (`grep swarm_router` → কেবল এই লাইন),
# আর `__all__`-এও নেই। কেউ `from api.routes import swarm_router` করলে `None`
# পাবেন এবং বুঝবেন না কেন। পরের ধাপে হয় মুছে ফেলা হবে, নইলে সত্যিই কেউ ব্যবহার
# করলে একটি স্পষ্ট deprecation warning দিতে হবে — আজকের মতো নীরব `None` নয়।
swarm_router = None

__all__ = list(_safe_imports.keys())
