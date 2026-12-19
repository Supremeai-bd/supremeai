"""Hermetic regression coverage for fail-closed Blue-Green rollout scheduling."""
from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

import pytest

from scripts.ci import blue_green_rollout as rollout

ROOT = Path(__file__).resolve().parents[2]
TARGET_SHA = "a" * 40
ACTIVE_URL = "https://active-api.onrender.com"
STANDBY_URL = "https://standby-api.onrender.com"


class _Response:
    def __init__(self, body: bytes = b"", status: int = 200):
        self._body = body
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self) -> bytes:
        return self._body


def _slots() -> tuple[rollout.BackendSlot, rollout.BackendSlot]:
    return (
        rollout.BackendSlot("api-blue", ACTIVE_URL, "/healthz", "ACTIVE_ID", "ACTIVE_KEY"),
        rollout.BackendSlot("api-green", STANDBY_URL, "/healthz", "STANDBY_ID", "STANDBY_KEY"),
    )


def _configure_rollout(monkeypatch: pytest.MonkeyPatch, *, current: str | None = ACTIVE_URL) -> None:
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "cf-test")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "account-test")
    monkeypatch.setenv("CLOUDFLARE_KV_NAMESPACE_ID", "namespace-test")
    monkeypatch.setenv("GITHUB_SHA", TARGET_SHA)
    monkeypatch.setenv("ACTIVE_ID", "srv-active123")
    monkeypatch.setenv("ACTIVE_KEY", "active-key")
    monkeypatch.setenv("STANDBY_ID", "srv-standby123")
    monkeypatch.setenv("STANDBY_KEY", "standby-key")
    monkeypatch.setattr(rollout, "build_pairs", lambda: (("ACTIVE_API_BACKEND", *_slots()),))
    monkeypatch.setattr(rollout, "read_kv_value", lambda *_args: current)


def test_registry_dependency_fails_closed_when_pyyaml_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(__import__("sys").modules, "yaml", None)

    with pytest.raises(RuntimeError, match="PyYAML is required"):
        rollout._load_registry_services()


def test_build_pairs_rejects_invalid_mcp_backup_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "RENDER_API_URL",
        "RENDER_PRIMARY_URL",
        "RENDER_WORKER_URL",
        "RENDER_SCRAPER_URL",
        "RENDER_MCP_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RENDER_MCP_BACKUP_URL", "http://not-a-render-origin.example")
    services = {
        name: {"production_url": f"https://{name}.onrender.com"}
        for name in ("api", "core", "worker", "scraper", "mcp")
    }

    with pytest.raises(ValueError, match="direct HTTPS Render origins"):
        rollout.build_pairs(services)


def test_backend_selection_rejects_unknown_pointer_and_identical_slots() -> None:
    slot_a, slot_b = _slots()
    with pytest.raises(ValueError, match="not one of"):
        rollout.select_standby_and_active("https://unknown.onrender.com", slot_a, slot_b)

    duplicate = rollout.BackendSlot("duplicate", ACTIVE_URL, "/healthz", "ID", "KEY")
    with pytest.raises(ValueError, match="distinct"):
        rollout.select_standby_and_active(ACTIVE_URL, slot_a, duplicate)


def test_pending_payload_requires_deploy_evidence_and_both_configured_slots() -> None:
    slot_a, slot_b = _slots()
    with pytest.raises(ValueError, match="deploy ID"):
        rollout.build_pending_rollout_payload(
            "ACTIVE_API_BACKEND", slot_b, slot_a, "", TARGET_SHA, "srv-active123", ACTIVE_URL
        )
    with pytest.raises(ValueError, match="initialized"):
        rollout.build_pending_rollout_payload(
            "ACTIVE_API_BACKEND", slot_b, slot_a, "dep-rollout123", TARGET_SHA, "srv-active123", None
        )

    missing_standby = rollout.BackendSlot("api-green", "", "/healthz", "ID", "KEY")
    with pytest.raises(ValueError, match="Both Blue-Green slots"):
        rollout.build_pending_rollout_payload(
            "ACTIVE_API_BACKEND", missing_standby, slot_a,
            "dep-rollout123", TARGET_SHA, "srv-active123", ACTIVE_URL,
        )


def test_backend_url_requires_direct_https_render_origin() -> None:
    assert rollout._normalize_backend_url("https://service.onrender.com/") == "https://service.onrender.com"
    for invalid in (
        "http://service.onrender.com",
        "https://user:pass@service.onrender.com",
        "https://service.onrender.com:8443",
        "https://service.onrender.com/path",
        "https://service.example.com",
    ):
        with pytest.raises(ValueError):
            rollout._normalize_backend_url(invalid)


def test_kv_read_treats_only_404_as_an_uninitialized_pointer(monkeypatch: pytest.MonkeyPatch) -> None:
    def raise_http_error(status: int):
        error = urllib.error.HTTPError("https://cf.example/kv", status, "failed", {}, io.BytesIO())
        monkeypatch.setattr(rollout.urllib.request, "urlopen", lambda *_args, **_kwargs: (_ for _ in ()).throw(error))

    raise_http_error(404)
    assert rollout.read_kv_value("account", "namespace", "token", "ACTIVE_API_BACKEND") is None

    raise_http_error(503)
    with pytest.raises(RuntimeError, match="HTTP 503"):
        rollout.read_kv_value("account", "namespace", "token", "ACTIVE_API_BACKEND")


def test_render_trigger_pins_exact_sha_and_requires_deploy_id(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = []

    def urlopen(request, *, timeout):
        requests.append((request, timeout))
        return _Response(b'{"id":"dep-rollout123"}', status=201)

    monkeypatch.setattr(rollout.urllib.request, "urlopen", urlopen)
    assert rollout.trigger_render_deploy("srv-standby123", "render-key", TARGET_SHA) == "dep-rollout123"
    request, timeout = requests[0]
    assert timeout == 20
    assert request.full_url == f"{rollout.RENDER_API_BASE}/services/srv-standby123/deploys"
    assert json.loads(request.data) == {"clearCache": "do_not_clear", "commitId": TARGET_SHA}

    monkeypatch.setattr(rollout.urllib.request, "urlopen", lambda *_args, **_kwargs: _Response(b'{}', status=201))
    assert rollout.trigger_render_deploy("srv-standby123", "render-key", TARGET_SHA) is None
    assert rollout.trigger_render_deploy("not-a-service", "render-key", TARGET_SHA) is None


def test_missing_active_pointer_is_initialized_without_starting_a_rollout(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_rollout(monkeypatch, current=None)
    deployed = []
    writes = []
    monkeypatch.setattr(rollout, "trigger_render_deploy", lambda *_args: deployed.append(True) or "dep-id")
    monkeypatch.setattr(
        rollout,
        "write_kv_value",
        lambda _account, _namespace, _token, key, value, **_kwargs: writes.append((key, value)) or True,
    )

    assert rollout.run_rollout() == 0
    assert writes == [("ACTIVE_API_BACKEND", ACTIVE_URL)]
    assert deployed == []


def test_run_rollout_persists_acknowledged_revision_and_active_pointer(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_rollout(monkeypatch)
    monkeypatch.setattr(rollout, "trigger_render_deploy", lambda *_args: "dep-rollout123")
    writes = []

    def write_kv(_account, _namespace, _token, key, value, *, ttl=None):
        writes.append((key, json.loads(value) if key.startswith("PENDING_") else value, ttl))
        return True

    monkeypatch.setattr(rollout, "write_kv_value", write_kv)

    assert rollout.run_rollout() == 0
    assert len(writes) == 1
    key, pending, ttl = writes[0]
    assert key == "PENDING_ROLLOUT_ACTIVE_API_BACKEND"
    assert ttl == rollout.PENDING_ROLLOUT_TTL_SECONDS
    assert pending["deploy_id"] == "dep-rollout123"
    assert pending["target_sha"] == TARGET_SHA
    assert pending["expected_active_url"] == ACTIVE_URL
    assert pending["standby_url"] == STANDBY_URL
    assert pending["old_active_service_id"] == "srv-active123"


def test_run_rollout_does_not_write_pending_after_render_trigger_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_rollout(monkeypatch)
    monkeypatch.setattr(rollout, "trigger_render_deploy", lambda *_args: None)
    writes = []
    monkeypatch.setattr(rollout, "write_kv_value", lambda *args, **kwargs: writes.append(args) or True)

    assert rollout.run_rollout() == 1
    assert writes == []


def test_run_rollout_fails_if_kv_read_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_rollout(monkeypatch)
    monkeypatch.setattr(rollout, "read_kv_value", lambda *_args: (_ for _ in ()).throw(RuntimeError("KV unavailable")))
    deployed = []
    monkeypatch.setattr(rollout, "trigger_render_deploy", lambda *_args: deployed.append(True) or "dep-id")

    assert rollout.run_rollout() == 1
    assert deployed == []


def test_run_rollout_fails_if_pending_write_is_not_confirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_rollout(monkeypatch)
    monkeypatch.setattr(rollout, "trigger_render_deploy", lambda *_args: "dep-rollout123")
    monkeypatch.setattr(rollout, "write_kv_value", lambda *_args, **_kwargs: False)

    assert rollout.run_rollout() == 1


def test_run_rollout_fails_closed_on_unknown_current_pointer(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_rollout(monkeypatch, current="https://unknown.onrender.com")
    deployed = []
    monkeypatch.setattr(rollout, "trigger_render_deploy", lambda *_args: deployed.append(True) or "dep-id")

    assert rollout.run_rollout() == 1
    assert deployed == []


def test_deploy_workflow_installs_registry_parser() -> None:
    workflow = (ROOT / ".github" / "workflows" / "_cd-deploy.yml").read_text(encoding="utf-8")
    blue_green_job = workflow.split("  blue-green-kv-switch:", 1)[1].split("\n  # ", 1)[0]
    assert "python -m pip install 'PyYAML==6.0.3'" in blue_green_job
