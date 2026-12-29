"""Roadmap I1 (2026-12-29): service inventory completeness gate tests.

`config/service_registry.yaml` হলো service SSOT — প্রতিটি বাস্তব service-এ owner,
deployment target ও (Render হলে) RENDER_*_SERVICE_ID runtime identity anchor।
Retired service health-contract থেকে অব্যাহতি পায়।
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]

_spec = importlib.util.spec_from_file_location("audit_service_inv", REPO / "ops" / "ci" / "service_inventory_owner_guard.py")
svc_guard = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("audit_service_inv", svc_guard)
_spec.loader.exec_module(svc_guard)

check_registry = svc_guard.check_registry


def test_live_registry_every_service_has_owner_and_target():
    data = yaml.safe_load((REPO / "config" / "service_registry.yaml").read_text(encoding="utf-8"))
    errors = check_registry(data)
    assert errors == [], errors
    services = data["services"]
    owners = {name: (spec or {}).get("owner") for name, spec in services.items()}
    assert all(owners.values()), owners
    # বাংলা: roadmap-এর primary services ক্যাটালগেই থাকতে হবে।
    for required in ("api_blue", "api_green", "worker_blue", "worker_green", "mcp_blue", "mcp_green", "brain", "browser", "cloudflare"):
        assert required in services, required


def test_render_services_carry_runtime_identity_anchor():
    data = yaml.safe_load((REPO / "config" / "service_registry.yaml").read_text(encoding="utf-8"))
    render_services = {n: s for n, s in data["services"].items() if (s or {}).get("platform") == "render"}
    assert render_services, "no render services found"
    for name, spec in render_services.items():
        anchor = (spec or {}).get("canonical_service_id_env") or ""
        assert anchor.startswith("RENDER_") and anchor.endswith("_SERVICE_ID"), f"{name}: {anchor}"


def test_retired_services_exempt_from_health_contract():
    data = yaml.safe_load((REPO / "config" / "service_registry.yaml").read_text(encoding="utf-8"))
    retired = {n: s for n, s in data["services"].items() if (s or {}).get("status") == "retired"}
    assert retired
    errors = check_registry(data)
    assert errors == [], errors
