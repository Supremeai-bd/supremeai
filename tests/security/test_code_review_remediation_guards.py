"""Mechanical regression guards for the 2026-11-05 Read-Only Security & Code Review findings."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.security.origin_validator import TrustedOriginMiddleware

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_vscode_release_workflow_has_no_hardcoded_signing_password_or_self_signed_cert() -> None:
    workflow = (REPO_ROOT / "public-mirror" / "packages" / "vscode-agent-monitor" / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "SupremeAI2026!" not in workflow, "Hardcoded signing password must never appear in release.yml"
    assert "New-SelfSignedCertificate" not in workflow, "Self-signed certificate generation must not be used in release.yml"
    assert "http://timestamp.digicert.com" not in workflow, "Insecure HTTP timestamp URL must not be used"
    assert "https://timestamp.digicert.com" in workflow


def test_cors_wildcards_and_manual_sse_wildcard_headers_removed() -> None:
    sse_route = (REPO_ROOT / "apps" / "core" / "api" / "routes" / "stream_chat_sse.py").read_text(encoding="utf-8")
    assert '"Access-Control-Allow-Origin": "*"' not in sse_route

    origin_validator = (REPO_ROOT / "apps" / "core" / "security" / "origin_validator.py").read_text(encoding="utf-8")
    assert 'origin or "*"' not in origin_validator

    standalone_app = (REPO_ROOT / "apps" / "core" / "ecosystem" / "standalone_app.py").read_text(encoding="utf-8")
    assert 'allow_origins=["*"]' not in standalone_app
    assert 'expose_headers=["*"]' not in standalone_app

    browser_server = (REPO_ROOT / "apps" / "browser" / "server.py").read_text(encoding="utf-8")
    assert 'allow_origins=["*"]' not in browser_server

    gateway_app = (REPO_ROOT / "apps" / "gateway" / "service" / "app.py").read_text(encoding="utf-8")
    assert r".*\.vercel\.app" not in gateway_app
    assert r".*\.workers\.dev" not in gateway_app


def test_hostile_origin_and_credentialed_preflight_negative_cases(monkeypatch) -> None:
    from core.config import settings

    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("CORS_ORIGINS", "https://supremeai.live,https://app.supremeai.live")
    monkeypatch.setattr(settings, "env", "production", raising=False)
    app = FastAPI()
    app.add_middleware(TrustedOriginMiddleware)

    @app.get("/api/private/data")
    async def private_data():
        return {"ok": True}

    client = TestClient(app)

    # 1. Hostile origin preflight must NOT receive Access-Control-Allow-Origin or Credentials
    preflight_hostile = client.options(
        "/api/private/data",
        headers={"Origin": "https://evil-attacker.example.com"},
    )
    assert "access-control-allow-origin" not in preflight_hostile.headers
    assert "access-control-allow-credentials" not in preflight_hostile.headers

    # 2. Hostile origin GET on non-public path in production must be blocked with 403
    get_hostile = client.get(
        "/api/private/data",
        headers={"Origin": "https://evil-attacker.example.com"},
    )
    assert get_hostile.status_code == 403

    # 3. Missing Origin preflight must NOT emit wildcard '*' with credentials
    preflight_no_origin = client.options("/api/private/data")
    assert preflight_no_origin.headers.get("access-control-allow-origin") != "*"
    assert "access-control-allow-credentials" not in preflight_no_origin.headers

    # 4. Trusted origin preflight receives exact origin + credentials
    preflight_trusted = client.options(
        "/api/private/data",
        headers={"Origin": "https://supremeai.live"},
    )
    assert preflight_trusted.headers.get("access-control-allow-origin") == "https://supremeai.live"
    assert preflight_trusted.headers.get("access-control-allow-credentials") == "true"


def test_ci_workflows_do_not_swallow_dependency_or_test_failures() -> None:
    browser_ci = (REPO_ROOT / "apps" / "browser" / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "pip install -r requirements.txt || true" not in browser_ci

    gateway_ci = (REPO_ROOT / "apps" / "gateway" / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "pip install -r service/requirements.txt || true" not in gateway_ci
    assert "pip install -r gateway/requirements.txt || true" not in gateway_ci
    assert "pytest gateway/tests/ -v || true" not in gateway_ci
    assert "pytest tests/ -v || true" not in gateway_ci

    vscode_ci = (REPO_ROOT / "public-mirror" / "packages" / "vscode-agent-monitor" / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "npm ci --ignore-scripts || npm install || true" not in vscode_ci
    assert "continue-on-error: true" not in vscode_ci


def test_previously_broken_python_files_parse_cleanly_without_bom() -> None:
    targets = [
        "gateway/gateway/main.py",
        "gateway/tests/api/_route_introspection.py",
        "backend/__init__.py",
        "browser/tests/conftest.py",
        "core/api/__init__.py",
        "scripts/agents/agent_solution_memory.py",
        "tests/conftest.py",
    ]
    for rel in targets:
        target_path = REPO_ROOT / rel
        if not target_path.exists():
            continue
        raw = target_path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM found in {rel}"
        ast.parse(raw.decode("utf-8"), filename=rel)


def test_root_gitignore_does_not_ignore_lockfiles() -> None:
    gitignore_lines = {
        line.strip()
        for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert "package-lock.json" not in gitignore_lines
    assert "yarn.lock" not in gitignore_lines
    assert "src-tauri/Cargo.lock" not in gitignore_lines


def test_phase0_canonical_service_registry_and_ssot_alignment() -> None:
    """Verify Phase 0 SSOT convergence across service_registry.yaml, plan_render_deploys.py,
    service_topology.yaml, canonical_name_registry.json, and MCP env.ts."""
    registry_path = REPO_ROOT / "config" / "service_registry.yaml"
    assert registry_path.exists(), "Canonical config/service_registry.yaml must exist"
    reg = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    services = reg.get("services") or {}

    # 1. Verify all Render services + edge/frontend/firebase exist in canonical registry
    for required_svc in ("api_blue", "api_green", "worker_blue", "worker_green", "mcp_blue", "mcp_green", "browser", "brain", "cloudflare", "frontend", "firebase"):
        assert required_svc in services, f"Missing service {required_svc} in config/service_registry.yaml"

    # The live Brain is maintained from the open-repo deployment source, not
    # from the monorepo Render blueprint. Keep the registry truthful so a
    # topology audit cannot silently route Brain checks to the primary API.
    brain = services["brain"]
    assert brain["source_repo"] == "Supremeai-bd/supremeai"
    assert brain["production_url"] == "https://supremeai-tiny-brain.onrender.com"
    assert brain["health_path"] == "/health"

    # 2. The deploy planner reads the canonical registry, not a second mapping.
    from ops.ci.plan_render_deploys import render_services

    assert render_services() == {name: spec for name, spec in services.items() if spec["platform"] == "render"}
    for spec in render_services().values():
        assert spec["canonical_service_id_env"].endswith("_SERVICE_ID")
        assert spec["canonical_api_key_env"].startswith("RENDER_API_")

    # 3. Verify core/config/service_topology.yaml watches active monorepo directories (core/**, studio/**, gateway/**)
    topo = yaml.safe_load((REPO_ROOT / "apps" / "core" / "config" / "service_topology.yaml").read_text(encoding="utf-8"))
    topo_services = topo.get("services") or {}
    assert "apps/core/**" in topo_services["core"]["watch_paths"]
    assert "apps/core/**" in topo_services["worker"]["watch_paths"]
    assert "studio/**" in topo_services["frontend"]["watch_paths"]
    assert "apps/gateway/**" in topo_services["api"]["watch_paths"]

    # 4. Verify MCP env.ts prefers canonical RENDER_*_SERVICE_ID over legacy *_SVC_ID (if present in checkout)
    mcp_env_path = REPO_ROOT / "infrastructure" / "mcp-control-plane" / "src" / "lib" / "env.ts"
    if mcp_env_path.exists():
        mcp_env_ts = mcp_env_path.read_text(encoding="utf-8")
        for canonical_id in (
            "RENDER_CORE_SERVICE_ID",
            "RENDER_WORKER_SERVICE_ID",
            "RENDER_SCRAPER_SERVICE_ID",
            "RENDER_MCP_SERVICE_ID",
            "RENDER_API_SERVICE_ID",
            "RENDER_BRAIN_SERVICE_ID",
        ):
            assert f'optional("{canonical_id}"' in mcp_env_ts, f"MCP env.ts must prefer canonical {canonical_id} first"

    # 5. Verify canonical_name_registry.json maps all legacy *_SVC_ID aliases
    canon_reg = json.loads((REPO_ROOT / "ops" / "ci" / "canonical_name_registry.json").read_text(encoding="utf-8"))
    render_canon = canon_reg["families"]["RENDER"]["canonical"]
    assert "RENDER_PRIMARY_SVC_ID" in render_canon["RENDER_CORE_SERVICE_ID"]
    assert "RENDER_BROWSER_SERVICE_ID" in render_canon["RENDER_SCRAPER_SERVICE_ID"]


def test_phase3_dockerfile_hygiene_and_post_merge_release_attestation_wiring() -> None:
    """Verify Phase 3 Dockerfile pin hygiene (zero gate-defeat '|| pip install')
    and post-merge /release public-path + per-service release_url wiring."""
    # 1. /release must be in supremeai_public_paths so AuthMiddleware does not block attestation with 401
    from core.config import Settings

    public_paths = Settings.model_fields["supremeai_public_paths"].default
    assert "/release" in public_paths
    assert "/health/release" in public_paths

    # 2. gateway/Dockerfile (and nested if present) must not contain '|| pip install' gate-defeat
    gw_docker = (REPO_ROOT / "apps" / "gateway" / "Dockerfile").read_text(encoding="utf-8")
    assert "|| pip install" not in gw_docker
    assert "COPY apps/gateway/requirements.lock /app/requirements.lock" in gw_docker

    gw_nested = REPO_ROOT / "gateway" / "apps" / "gateway" / "Dockerfile"
    if gw_nested.exists():
        gw_nested_docker = gw_nested.read_text(encoding="utf-8")
        assert "|| pip install" not in gw_nested_docker

    # 3. unified-pipeline.yml (via reusable _cd-deploy.yml) must pass the release URL resolved for the exact service ID
    unified_wf = (REPO_ROOT / ".github" / "workflows" / "unified-pipeline.yml").read_text(encoding="utf-8")
    ci_pr_wf = (REPO_ROOT / ".github" / "workflows" / "ci-pr.yml").read_text(encoding="utf-8")
    deploy_wf = (REPO_ROOT / ".github" / "workflows" / "_cd-deploy.yml").read_text(encoding="utf-8")
    assert "uses: ./.github/workflows/_cd-deploy.yml" in unified_wf
    assert "RELEASE_URL: ${{ steps.deploy.outputs.release_url }}" in deploy_wf
    assert "python ops/ops/wiring_atlas.py --check" in ci_pr_wf

    # 4. render_canary.py must parse both quoted JSON and CLI-stripped unquoted RENDER_CANARY_URLS_JSON
    from ops.ci.render_canary import parse_canary_targets

    unquoted = (
        "[{name:primary,url:https://supremeai-primary-node-5xso.onrender.com/health/live},"
        "{name:api,url:https://supremeai-api-ulw0.onrender.com/healthz}]"
    )
    parsed = parse_canary_targets(unquoted)
    assert len(parsed) == 2
    assert parsed[0] == {"name": "primary", "url": "https://supremeai-primary-node-5xso.onrender.com/health/live"}
    assert parsed[1] == {"name": "api", "url": "https://supremeai-api-ulw0.onrender.com/healthz"}


def test_mcp_tower_production_readiness_guards() -> None:
    """Verify MCP Control Plane production-readiness guards:
    - Canonical Render serviceId/url and Infisical projectId fallbacks in env.ts
    - Optional providers do not force overallStatus to 'down' when unconfigured
    - Remediation rules do not hardcode 'srv-auto-fix-demo' and KillSwitch guards L2 mode
    - Deploy trigger never fetches or modifies runtime credentials
    """
    mcp_root = REPO_ROOT / "infrastructure" / "mcp-control-plane" / "src"
    if not (mcp_root / "lib" / "env.ts").exists():
        pytest.skip("mcp-control-plane source removed from this repo in #2571")
    env_ts = (mcp_root / "lib" / "env.ts").read_text(encoding="utf-8")
    assert "srv-dau7c9ek1f9s73almn0g" in env_ts
    assert 'optional("RENDER_MCP_SERVICE_ID")' in env_ts
    assert 'optional("RENDER_API_PAYKARI")' in env_ts
    assert "srv-dabm7inqj5pc738jkrt0" not in env_ts
    assert "92aa20c4-aef5-4e33-82bd-efb06058aaf0" in env_ts
    assert "https://supremeai.live/cf-health" in env_ts

    engine_ts = (mcp_root / "health" / "engine.ts").read_text(encoding="utf-8")
    assert "OPTIONAL_PROVIDERS" in engine_ts
    assert "http_probe_fallback" in engine_ts

    rules_ts = (mcp_root / "remediation" / "rules.ts").read_text(encoding="utf-8")
    assert "srv-auto-fix-demo" not in rules_ts
    assert "env.render.primary.serviceId" in rules_ts

    killswitch_ts = (mcp_root / "remediation" / "killswitch.ts").read_text(encoding="utf-8")
    assert "areCoreDependenciesVerified" in killswitch_ts
    assert "getEffectiveMode" in killswitch_ts

    trigger_py = (REPO_ROOT / "ops" / "ci" / "render_trigger_deploy.py").read_text(encoding="utf-8")
    assert "get_env_vars(" not in trigger_py
    assert "update_env_vars(" not in trigger_py
    assert "REQUIRE_EXPECTED_SHA" in trigger_py
    assert "_allow_ci_fallback" in trigger_py


def test_render_trigger_deploy_strict_ci_sha_and_fallback_guard(monkeypatch, tmp_path) -> None:
    """Verify strict CI mode (REQUIRE_EXPECTED_SHA=1) fails closed with exit 2 and
    writes fallback_allowed=true when service ID, API key, or commit indexing is missing,
    while terminal build_failed returns exit 1 without fallback_allowed."""
    import ops.ci.render_trigger_deploy as rtd

    gh_out = tmp_path / "github_output.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))
    monkeypatch.setattr(rtd, "REQUIRE_EXPECTED_SHA", True)
    monkeypatch.setattr(rtd, "RENDER_WAIT", True)
    monkeypatch.delenv("RENDER_API_KEY", raising=False)
    monkeypatch.delenv("RENDER_HEALTH_PATH", raising=False)
    monkeypatch.delenv("RENDER_SERVICE_ID", raising=False)
    monkeypatch.delenv("RENDER_SVC_ID", raising=False)

    # 1. Missing service ID -> exit 2 + fallback_allowed=true
    assert rtd.main() == 2
    assert "fallback_allowed=true" in gh_out.read_text(encoding="utf-8")

    # 2. Missing commit SHA -> exit 2 + fallback_allowed=true
    gh_out.write_text("", encoding="utf-8")
    monkeypatch.setenv("RENDER_SERVICE_ID", "srv-test")
    monkeypatch.setenv("RENDER_API_KEY", "rnd_test")
    monkeypatch.delenv("EXPECTED_SHA", raising=False)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    assert rtd.main() == 2
    assert "fallback_allowed=true" in gh_out.read_text(encoding="utf-8")

    # 3. Unindexed commit SHA (404 "does not have a commit") -> refuses branch-HEAD fallback, exit 2
    gh_out.write_text("", encoding="utf-8")
    monkeypatch.setenv("EXPECTED_SHA", "a" * 40)

    class _UnindexedCommitClient:
        def trigger_deploy(self, svc_id: str, commit_id: str | None = None):
            if commit_id != "a" * 40:
                pytest.fail("Refusing to trigger a different commit")
            raise rtd.RenderApiError(
                "Service does not have a commit",
                status=404,
                body="Service does not have a commit",
            )

    monkeypatch.setattr(
        rtd, "RenderClient", lambda **_kwargs: _UnindexedCommitClient()
    )
    assert rtd.main() == 2
    assert "fallback_allowed=true" in gh_out.read_text(encoding="utf-8")

    # 4. Real build failure -> exit 1 and NO fallback_allowed
    gh_out.write_text("", encoding="utf-8")

    class _BuildFailedClient:
        def get_deploy(self, deploy_id: str, svc_id: str):
            return {"id": deploy_id, "status": "build_failed"}

    assert (
        rtd.wait_for_terminal_state(_BuildFailedClient(), "srv-test", {"id": "dep-123"}, expected_sha="a" * 40) == 1
    )
    assert gh_out.read_text(encoding="utf-8") == "deploy_id=dep-123\n"


@pytest.mark.parametrize(("deploy_status", "actual_sha", "actual_id", "exit_code", "output"), [
    ("live", "a" * 40, "dep-test", 0, f"verified_sha={'a' * 40}"),
    ("live", "b" * 40, "dep-test", 2, "fallback_allowed=true"),
    ("live", None, "dep-test", 2, "fallback_allowed=true"),
    ("live", "a" * 40, None, 2, "fallback_allowed=true"),
    ("live", "a" * 40, "dep-other", 2, "fallback_allowed=true"),
    ("build_failed", "a" * 40, "dep-test", 1, ""),
])
def test_render_ci_attests_only_live_deploy_of_the_tested_revision(
    monkeypatch, tmp_path, deploy_status, actual_sha, actual_id, exit_code, output,
):
    import ops.ci.render_trigger_deploy as rtd

    class _Client:
        def trigger_deploy(self, svc_id, *, commit_id):
            if commit_id != "a" * 40:
                pytest.fail("Wrong CI commit requested")
            return {"id": "dep-test"}

        def get_deploy(self, deploy_id, svc_id):
            assert deploy_id == "dep-test"
            return {"deploy": {"id": actual_id, "status": deploy_status, "commit": {"id": actual_sha}}}

    gh_output = tmp_path / "output"
    gh_output.touch()
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_output))
    monkeypatch.setenv("RENDER_SERVICE_ID", "srv-test")
    monkeypatch.setenv("RENDER_API_KEY", "fixture-key")
    monkeypatch.setenv("EXPECTED_SHA", "a" * 40)
    monkeypatch.setenv("PR_HEAD_SHA", "c" * 40)  # Never use a different PR head.
    monkeypatch.setattr(rtd, "REQUIRE_EXPECTED_SHA", True)
    monkeypatch.setattr(rtd, "RENDER_WAIT", False)  # Strict mode must still poll.
    monkeypatch.delenv("RENDER_HEALTH_PATH", raising=False)
    monkeypatch.setattr(rtd, "RenderClient", lambda **_kwargs: _Client())
    assert rtd.main() == exit_code
    outputs = dict(line.split("=", 1) for line in gh_output.read_text(encoding="utf-8").splitlines())
    assert outputs.pop("deploy_id") == "dep-test"
    assert outputs == dict(line.split("=", 1) for line in output.splitlines())


def test_studio_vite_chunk_splitting_and_frontend_pulse_guards() -> None:
    """Verify studio Vite build chunk isolation, conditional sourcemaps, reduced-motion CSS,
    and live FrontendPulse dashboard integration."""
    vite_path = REPO_ROOT / "studio" / "vite.config.ts"
    if not vite_path.is_file():
        pytest.skip("Legacy studio frontend retired to supremeai-archive; skipping studio Vite guards")
    vite_cfg = vite_path.read_text(encoding="utf-8")
    assert "process.env.BUILD_SOURCEMAP === 'true'" in vite_cfg
    assert "manualChunks(id)" in vite_cfg
    assert "'vendor-3d'" in vite_cfg
    assert "'vendor-code-editor'" in vite_cfg
    assert "'vendor-viz'" in vite_cfg

    app_css = (REPO_ROOT / "studio" / "src" / "app.css").read_text(encoding="utf-8")
    assert "prefers-reduced-motion: reduce" in app_css
    assert ".pulse-score-ring" in app_css
    assert ".pulse-budget-track" in app_css

    pulse_svelte = (
        REPO_ROOT / "studio" / "src" / "lib" / "components" / "admin" / "Analytics" / "FrontendPulse.svelte"
    ).read_text(encoding="utf-8")
    assert "PerformanceNavigationTiming" in pulse_svelte
    assert "PerformanceResourceTiming" in pulse_svelte

    dashboard_svelte = (
        REPO_ROOT / "studio" / "src" / "lib" / "components" / "admin" / "Analytics" / "Dashboard.svelte"
    ).read_text(encoding="utf-8")
    assert "import FrontendPulse from './FrontendPulse.svelte';" in dashboard_svelte
    assert "analyticsView === 'pulse'" in dashboard_svelte





