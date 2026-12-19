"""Helper for classifying failed Render deploys without bloating platform_agent_check.py."""

import json


def classify_failed_deploy(svc_id: str, name: str, state: str, api_key: str, http_fn, record_fn) -> None:
    """Classify a failed Render deploy as suspended (WARN), live 2xx (WARN), or outage (FAIL)."""
    # বাংলা মন্তব্য (#2386): ব্যর্থ deploy ≠ নিচ্ছে সার্ভিস — Render আগের ভার্সনে রোলব্যাক রাখে।
    svc_status, svc_body, _ = http_fn(
        "GET",
        f"https://api.render.com/v1/services/{svc_id}",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    service = {}
    if svc_status == 200:
        try:
            service = json.loads(svc_body).get("service") or {}
        except ValueError:
            service = {}
    details = service.get("serviceDetails") or {}
    if details.get("suspended") == "suspended":
        record_fn(
            "render",
            f"deploy[{name}]",
            None,
            f"latest deploy status={state}; service suspended — owner must resume in Render dashboard",
            alert=True,
        )
        return
    base = details.get("url") or ""
    health_status = 0
    if isinstance(base, str) and base.startswith("https://"):
        root = base.rstrip("/")
        health_status, _, _ = http_fn("GET", f"{root}/health")
        if not 200 <= health_status < 300:
            alt, _, _ = http_fn("GET", f"{root}/")
            if 200 <= alt < 300:
                health_status = 200
    if 200 <= health_status < 300:
        record_fn(
            "render",
            f"deploy[{name}]",
            None,
            f"latest deploy status={state} but previous version is serving (health 200) — re-deploy needed, no outage",
            alert=True,
        )
    else:
        record_fn(
            "render",
            f"deploy[{name}]",
            False,
            f"latest deploy status={state}; service health HTTP {health_status}",
        )
