"""render.yaml ↔ service_registry coverage ratchet (2026-12-07 audit P1).

বাংলা: registry-তে Render-এর ৮টা service, কিন্তু render.yaml blueprint-এ মাত্র ৩টা।
বাকি ৫টা (blue/green standby slot-গুলো + brain) Render dashboard-এ হাতে বানানো —
blueprint থেকে rebuild করলে এগুলো হারাবে।
এগুলো সরাসরি render.yaml-এ যোগ করলে Blueprint sync duplicate service বানাতে পারে, তাই
আগে live service blueprint-এ import করতে হবে। ততদিন এই test:
  * gap-টা নাম ধরে স্পষ্ট রাখে (নতুন dashboard-only service যোগ হলে fail);
  * কোনো service blueprint-এ এলে allowlist থেকে সরাতে বাধ্য করে (ratchet শুধু কমে)।
"""

from __future__ import annotations

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]

# registry key -> why it is not (yet) in render.yaml. Shrink-only.
DASHBOARD_MANAGED = {
    "api_green": "supremeai-api-green — blue/green Slot B (standby); rollout-controller managed, not in the static blueprint",
    "mcp_green": "supremeai-mcp-green — blue/green Slot B (standby); rollout-controller managed, not in the static blueprint",
    "worker_blue": "supremeai-worker-blue — blue/green Slot A; created in the Render dashboard, import into the blueprint before adding",
    "worker_green": "supremeai-worker-green — blue/green Slot B (the scraper node); dashboard-managed, not in the static blueprint",
    "brain": "supremeai-brain — dashboard-managed (core/services/brain/Dockerfile)",
}


def _registry_render_services() -> dict[str, str]:
    data = yaml.safe_load(
        (REPO / "config/service_registry.yaml").read_text(encoding="utf-8")
    )
    services = data.get("services", data)
    return {
        key: spec["render_name"]
        for key, spec in services.items()
        if isinstance(spec, dict)
        and spec.get("platform") == "render"
        and spec.get("render_name")
    }


def _blueprint_names() -> set[str]:
    data = yaml.safe_load((REPO / "render.yaml").read_text(encoding="utf-8"))
    return {svc["name"] for svc in data.get("services", [])}


def test_registry_parses_and_has_render_services():
    services = _registry_render_services()
    assert {"api_blue", "api_green", "worker_blue", "worker_green", "mcp_blue", "brain"} <= set(services), services


def test_every_render_service_is_in_blueprint_or_explicitly_dashboard_managed():
    blueprint = _blueprint_names()
    missing = {
        k: n for k, n in _registry_render_services().items() if n not in blueprint
    }
    unexplained = sorted(set(missing) - set(DASHBOARD_MANAGED))
    assert not unexplained, (
        f"Render services absent from render.yaml without justification: {unexplained}. "
        "Add them to the blueprint (import the live service first) or to DASHBOARD_MANAGED with a reason."
    )


def test_dashboard_allowlist_only_shrinks():
    blueprint = _blueprint_names()
    services = _registry_render_services()
    stale = sorted(
        k for k in DASHBOARD_MANAGED if k not in services or services[k] in blueprint
    )
    assert not stale, (
        f"Remove from DASHBOARD_MANAGED (now in render.yaml or gone from registry): {stale}"
    )


def test_blueprint_has_no_unregistered_services():
    registered = set(_registry_render_services().values())
    orphans = sorted(_blueprint_names() - registered)
    assert not orphans, (
        f"render.yaml services missing from config/service_registry.yaml: {orphans}"
    )
