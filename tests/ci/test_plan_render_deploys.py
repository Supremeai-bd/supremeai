"""Offline checks of the deploy planner used by the unified workflow."""

import json
import sys

import pytest

from ops.ci import plan_render_deploys as planner

# বাংলা মন্তব্য (#1502): শুধু native MCP repo-root runtime assets নেয়;
# Docker core/scraper/worker images-এর context-এর বাইরে bootstrap কপি হয় না।
_RUNTIME_SERVICES = {"mcp_blue"}
_BOOTSTRAP = "ops/runtime/infisical_bootstrap.py"


@pytest.mark.parametrize(
    ("path", "api_registered", "services", "unregistered"),
    [
        (_BOOTSTRAP, True, _RUNTIME_SERVICES | {"api_blue", "api_green"}, []),
        (_BOOTSTRAP, False, _RUNTIME_SERVICES | {"api_green"}, ["api_blue:RENDER_API_SERVICE_ID"]),
        ("ops/runtime/other.py", True, set(), []),
        ("apps/gateway/service/app.py", True, {"api_blue", "api_green"}, []),
        ("docs/INDEX.md", True, set(), []),
        ("ops/lib/render_client.py", True, set(), []),
    ],
    ids=["copied-bootstrap", "missing-api-id", "other-runtime-file", "gateway-only", "docs-only", "ci-client-only"],
)
def test_changed_paths_emit_expected_matrix(monkeypatch, tmp_path, capsys, path, api_registered, services, unregistered):
    for service, spec in planner.render_services().items():
        id_env = spec["canonical_service_id_env"]
        for name in (id_env, *spec.get("service_id_aliases", ())):
            monkeypatch.delenv(name, raising=False)
        if service != "api_blue" or api_registered:
            monkeypatch.setenv(id_env, f"srv-{service.replace('_', '')}")

    output = tmp_path / "github_output"
    monkeypatch.setattr(planner, "changed_files", lambda _base, _head: [path])
    monkeypatch.setattr(sys, "argv", ["plan_render_deploys.py", "--base", "base", "--head", "head", "--output", str(output)])

    assert planner.main() == 0
    outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
    matrix = json.loads(outputs["matrix"])["include"]
    assert {item["service"]: item["service_id"] for item in matrix} == {svc: f"srv-{svc.replace('_', '')}" for svc in services}
    assert outputs["has_services"] == ("true" if services else "false")
    assert json.loads(outputs["unregistered"]) == unregistered
    log = capsys.readouterr()
    # The workflow gets the real matrix; the run log only gets a summary.
    assert json.loads(log.out) == {
        "changed_files": [path],
        "selected_service_count": len(services),
        "unregistered": unregistered,
    }
    assert ("::warning::api_blue:" in log.err) == bool(unregistered)


@pytest.mark.parametrize("force", [False, True], ids=["push", "rollback"])
def test_mcp_cutover_uses_the_same_target_and_only_paykari_key(monkeypatch, tmp_path, force):
    monkeypatch.setenv("RENDER_MCP_SERVICE_ID", "srv-replacement")
    monkeypatch.setenv("RENDER_MCP_SVC_ID", "srv-retired")
    monkeypatch.setenv("RENDER_MCP_URL", "https://stale.onrender.com")
    monkeypatch.setattr(planner, "changed_files", lambda *_: ["infra/mcp-control-plane/src/index.ts"])
    out = tmp_path / "matrix"
    args = ["plan_render_deploys.py", "--targets", "mcp_blue", "--output", str(out)]
    if force:
        args += ["--force", "--require-configured"]
    monkeypatch.setattr(sys, "argv", args)
    assert planner.main() == 0
    outputs = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert json.loads(outputs["matrix"])["include"] == [{
        "service": "mcp_blue", "display_name": "mcp-blue", "service_id": "srv-replacement", "api_key_env": "RENDER_API_PAYKARI",
        "api_key_alias_env": "RENDER_API_KEY_PAYKARI", "health_path": "/health",
    }]


def test_mcp_rollback_does_not_fall_back_to_the_old_id(monkeypatch, capsys):
    monkeypatch.delenv("RENDER_MCP_SERVICE_ID", raising=False)
    monkeypatch.setenv("RENDER_MCP_SVC_ID", "srv-retired")
    monkeypatch.setattr(sys, "argv", ["plan_render_deploys.py", "--force", "--targets", "mcp_blue", "--require-configured"])
    with pytest.raises(SystemExit, match="2"):
        planner.main()
    assert "mcp_blue:RENDER_MCP_SERVICE_ID" in capsys.readouterr().err


def test_production_push_does_not_deploy_ci_runner(monkeypatch, tmp_path):
    out = tmp_path / "matrix"
    monkeypatch.setenv("RENDER_CI_RUNNER_SERVICE_ID", "srv-inactive")
    monkeypatch.setattr(planner, "changed_files", lambda *_: ["ops/ci/render_trigger_deploy.py"])
    monkeypatch.setattr(sys, "argv", ["plan_render_deploys.py", "--output", str(out)])
    assert planner.main() == 0
    assert "matrix={\"include\":[]}" in out.read_text()


def test_cutover_must_not_reuse_inactive_auxiliary_runner(monkeypatch, capsys):
    monkeypatch.setenv("RENDER_MCP_SERVICE_ID", "srv-cirunner")
    monkeypatch.setenv("RENDER_BRAIN_SERVICE_ID", "srv-cirunner")
    monkeypatch.setattr(sys, "argv", ["plan_render_deploys.py", "--force", "--targets", "mcp_blue"])
    with pytest.raises(SystemExit, match="2"):
        planner.main()
    assert "registered to another role" in capsys.readouterr().err


@pytest.mark.parametrize("service,context", [
    ("worker_green", "apps/core"), ("worker_blue", "apps/core"), ("brain", "apps/core/services/brain"),
])
def test_docker_services_watch_only_their_build_context(service, context):
    # বাংলা মন্তব্য (#1502): sibling image বদলালেই অকারণে rebuild নয়।
    spec = planner.render_services()[service]
    assert spec["docker_context"] == context
    assert spec["watch_paths"] == [context + "/**", "render.yaml"]


def test_browser_watches_only_files_its_dockerfile_copies():
    # বাংলা মন্তব্য (#1502 part 3 / P0-2): browser/Dockerfile = requirements.txt + top-level *.py।
    spec = planner.render_services()["browser"]
    assert spec["docker_context"] == "apps/browser"
    assert spec["watch_paths"] == ["apps/browser/Dockerfile", "apps/browser/requirements.txt", "apps/browser/*.py", "render.yaml"]
    assert spec["exclude_paths"] == ["apps/browser/*/**"]
    dockerfile = (planner.REGISTRY.parents[1] / "apps/browser/Dockerfile").read_text()
    copies = [line.split()[-2] for line in dockerfile.splitlines() if line.startswith("COPY")]
    assert copies == ["requirements.txt", "*.py"]


@pytest.mark.parametrize("path,expected", [
    # বাংলা মন্তব্য (#1502 part 3): image-এ না যাওয়া/runtime-এ না চলা test → rebuild নয়।
    ("apps/gateway/tests/test_app.py", set()),
    ("apps/core/tests/test_main.py", set()),
    ("apps/core/tests/fixtures/sample.json", set()),
    ("apps/browser/tests/test_main.py", set()),
    ("apps/browser/ghost_tower/launch_manual_login.py", set()),
    ("apps/browser/pyproject.toml", set()),
    ("apps/browser/LICENSE", set()),
    # বাস্তব build input এখনো ঠিক image বাছে।
    ("apps/browser/server.py", {"browser"}),
    ("apps/browser/requirements.txt", {"browser"}),
    ("apps/browser/Dockerfile", {"browser"}),
    ("apps/gateway/service/admin_auth.py", {"api_blue", "api_green"}),
    # Dead API watch globs and uncopied files must not spend a build.
    ("config/routing_policy_v2.yaml", set()),
    ("ops/lib/utility.py", set()),
    # Native MCP runtime uses the control-plane tree and bootstrap, not these.
    ("backend/mcp_adapters/transport.py", set()),
    ("apps/core/mcp_adapters/transport.py", {"worker_green", "worker_blue"}),
    ("mcp.json", set()),
    ("ops/runtime/other.py", set()),
    ("infra/mcp-control-plane/test_registry.ts", set()),
    ("infra/mcp-control-plane/test/test_semantic_router.ts", set()),
    ("infra/mcp-control-plane/docs/FEDERATION.md", set()),
    ("infra/mcp-control-plane/README.md", set()),
    ("infra/mcp-control-plane/src/index.ts", {"mcp_blue"}),
    ("apps/core/test_helpers.py", {"worker_green", "worker_blue"}),
    ("apps/core/services/brain/tests_note.py", {"worker_green", "worker_blue", "brain"}),
])
def test_dockerignored_or_unused_test_paths_do_not_rebuild(monkeypatch, tmp_path, path, expected):
    for service, spec in planner.render_services().items():
        monkeypatch.setenv(spec["canonical_service_id_env"], f"srv-{service.replace('_', '')}")
    out = tmp_path / "matrix"
    monkeypatch.setattr(planner, "changed_files", lambda *_: [path])
    monkeypatch.setattr(sys, "argv", ["planner", "--output", str(out)])
    assert planner.main() == 0
    outputs = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert {s["service"] for s in json.loads(outputs["matrix"])["include"]} == expected


def test_api_test_exclusion_is_backed_by_root_dockerignore():
    root = planner.REGISTRY.parents[1]
    ignored = {line.strip() for line in (root / ".dockerignore").read_text().splitlines()}
    assert "apps/gateway/tests/" in ignored
    assert "apps/gateway/tests/**" in planner.render_services()["api_blue"]["exclude_paths"]


def test_core_tests_are_not_executed_by_the_image():
    # বাংলা: core/.dockerignore tests রাখে, কিন্তু Dockerfile-এ কোনো test step নেই।
    dockerfile = (planner.REGISTRY.parents[1] / "apps/core/Dockerfile").read_text()
    assert "pytest" not in dockerfile and "tests/" not in dockerfile
    for name in ("worker_green", "worker_blue"):
        assert planner.render_services()[name]["exclude_paths"] == ["apps/core/tests/**"]


@pytest.mark.parametrize("pattern", ["core/**", "../worker/**", "/browser/**", "browser-other/**", "**"])
def test_context_guard_rejects_unrelated_or_escaping_watch_pattern(pattern):
    with pytest.raises(ValueError, match="watch_paths"):
        planner.validate_build_contexts({"scraper": {
            "dockerfile": "apps/browser/Dockerfile", "docker_context": "browser", "watch_paths": [pattern],
        }})


@pytest.mark.parametrize("context", ["../core", "/core", "core/**", ""])
def test_context_guard_rejects_invalid_context(context):
    with pytest.raises(ValueError, match="docker_context"):
        planner.validate_build_contexts({"core": {
            "dockerfile": "apps/core/Dockerfile", "docker_context": context, "watch_paths": ["core/**"],
        }})


def test_context_guard_rejects_missing_docker_context():
    with pytest.raises(ValueError, match="docker_context"):
        planner.validate_build_contexts({"brain": {"dockerfile": "apps/core/services/brain/Dockerfile"}})


def test_finops_watch_path_topology_is_aligned():
    import yaml

    root = planner.REGISTRY.parents[1]
    registry = yaml.safe_load(planner.REGISTRY.read_text(encoding="utf-8"))["services"]
    topology = yaml.safe_load((root / "apps/core/config/service_topology.yaml").read_text(encoding="utf-8"))["services"]
    for topo_key, reg_key in (("api", "api_blue"), ("mcp", "mcp_blue")):
        assert topology[topo_key]["watch_paths"] == registry[reg_key]["watch_paths"]
        assert topology[topo_key].get("exclude_paths", []) == registry[reg_key].get("exclude_paths", [])


def test_native_mcp_and_suspended_runner_are_not_misclassified_as_docker():
    # বাংলা: node build/start rootDir-এর বাইরেও runtime assets নেয়; শুধু ব্যবহৃত bootstrap-টি দেখা হবে।
    specs = planner.render_services()
    planner.validate_build_contexts({n: specs[n] for n in ("mcp_blue",)})
    assert "ops/runtime/infisical_bootstrap.py" in specs["mcp_blue"]["watch_paths"]
    assert "ops/runtime/**" not in specs["mcp_blue"]["watch_paths"]
    assert specs["mcp_blue"]["exclude_paths"] == [
        "infra/mcp-control-plane/test_*.ts",
        "infra/mcp-control-plane/test/**",
        "infra/mcp-control-plane/*.md",
        "infra/mcp-control-plane/**/*.md",
    ]


def test_registry_loading_enforces_context_guard(monkeypatch):
    def reject(services):
        raise ValueError("watch_paths invalid fixture")

    monkeypatch.setattr(planner, "validate_build_contexts", reject)
    with pytest.raises(ValueError, match="watch_paths"):
        planner.render_services()


@pytest.mark.parametrize("path,expected", [
    ("apps/core/main.py", {"worker_green", "worker_blue"}),
    ("apps/core/services/brain/main.py", {"worker_green", "worker_blue", "brain"}),
    ("apps/core/services/worker/main.py", {"worker_green", "worker_blue"}),
    ("apps/browser/main.py", {"browser"}),
    ("apps/gateway/service/app.py", {"api_blue", "api_green"}),
    ("apps/core/requirements.lock", {"worker_green", "worker_blue"}),
    ("pyproject.toml", set()),
    ("docs/README.md", set()),
    # Registry edits intentionally widen verification once to every production Render role.
    ("config/service_registry.yaml", {"api_green", "worker_blue", "brain", "worker_green", "browser", "api_blue", "mcp_blue"}),
    ("render.yaml", {"api_green", "worker_blue", "brain", "worker_green", "browser", "api_blue", "mcp_blue"}),
])
def test_real_build_inputs_still_select_exact_images(monkeypatch, tmp_path, path, expected):
    for service, spec in planner.render_services().items():
        monkeypatch.setenv(spec["canonical_service_id_env"], f"srv-{service.replace('_', '')}")
    out = tmp_path / "matrix"
    monkeypatch.setattr(planner, "changed_files", lambda *_: [path])
    monkeypatch.setattr(sys, "argv", ["planner", "--output", str(out)])
    assert planner.main() == 0
    outputs = dict(line.split("=", 1) for line in out.read_text().splitlines())
    selected = {s["service"] for s in json.loads(outputs["matrix"])["include"]}
    assert selected == expected


@pytest.mark.parametrize("patterns", [None, [], "core/**"])
def test_context_guard_requires_explicit_watch_list(patterns):
    with pytest.raises(ValueError, match="watch_paths"):
        planner.validate_build_contexts({"core": {
            "dockerfile": "apps/core/Dockerfile", "docker_context": "core", "watch_paths": patterns,
        }})


def test_native_runtime_exception_is_backed_by_blueprint():
    import yaml

    root = planner.REGISTRY.parents[1]
    blueprint = yaml.safe_load((root / "render.yaml").read_text())
    native = next(s for s in blueprint["services"] if s["name"] == "supremeai-mcp-blue")
    spec = planner.render_services()["mcp_blue"]
    assert spec["runtime"] == native["env"] == "node"
    assert spec["root_dir"] == native["rootDir"]
    assert "../../ops/runtime/infisical_bootstrap.py" in native["startCommand"]


def test_worker_tracks_live_core_image_instead_of_orphan_worker_dockerfile():
    # বাংলা: read-only live Render config-এ worker rootDir=core + Dockerfile।
    spec = planner.render_services()["worker_blue"]
    assert spec["dockerfile"] == "apps/core/Dockerfile"
    assert spec["docker_context"] == "apps/core"
    assert spec["entrypoint"] == "uvicorn worker:app --host 0.0.0.0 --port 8080"


def test_edge_gateway_build_uses_a_complete_locked_install():
    # বাংলা মন্তব্য (#1605): lock শুধু ফাইল হিসেবে নয়, manifest ও CI consumer-সহ পরীক্ষা।
    import subprocess

    import yaml

    root = planner.REGISTRY.parents[1]
    edge = root / "infra/edge-gateway"
    lock_path = edge / "package-lock.json"
    assert lock_path.is_file(), "edge install needs a committed lockfile"
    assert subprocess.run(
        ["git", "check-ignore", "--no-index", "-q", str(lock_path)], cwd=root,
        check=False,
    ).returncode == 1, "edge lock must not be ignored"
    manifest = json.loads((edge / "package.json").read_text())
    lock = json.loads(lock_path.read_text())
    assert lock["lockfileVersion"] == 3
    for key in ("name", "version", "dependencies", "devDependencies"):
        assert lock["packages"][""][key] == manifest[key]
    for name, package in lock["packages"].items():
        if name:
            assert package["version"], name
            assert package["resolved"].startswith("https://registry.npmjs.org/"), name
            assert package["integrity"].startswith("sha512-"), name
    workflow = yaml.safe_load((root / ".github/workflows/ci-pr.yml").read_text())
    steps = workflow["jobs"]["edge-gateway"]["steps"]
    setup = next(step for step in steps if step.get("uses", "").startswith("actions/setup-node@"))
    assert setup["with"]["cache-dependency-path"] == "infra/edge-gateway/package-lock.json"
    commands = next(step["run"] for step in steps if "npm test" in step.get("run", ""))
    lines = [line.strip() for line in commands.splitlines()]
    assert "npm ci --no-audit --no-fund" in lines
    assert not any(line.startswith("npm install") for line in lines)
    assert lines.index("npm ci --no-audit --no-fund") < lines.index("npm run typecheck") < lines.index("npm test")


def test_brain_image_installs_its_runtime_manifest():
    # বাংলা মন্তব্য (#1605): পুরনো image-এর direct pins অক্ষত; transitive lock দাবি নয়।
    brain = planner.REGISTRY.parents[1] / "apps/core/services/brain"
    manifest = [
        line.strip() for line in (brain / "requirements.txt").read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert manifest == ["fastapi==0.162.0", "uvicorn==0.54.0", "pydantic==2.14.1", "fastembed==0.7.0"]
    docker = (brain / "Dockerfile").read_text().splitlines()
    copy = "COPY --chown=supremeai:supremeai requirements.txt ./"
    install = "RUN pip install --no-cache-dir -r requirements.txt"
    runtime_copy = "COPY --chown=supremeai:supremeai main.py schemas.py router.py security_policy.py experience_store.py semantic_encoder.py brain_capability_contract.py brain_dynamic_planner.py brain_semantic_planner.py visual_advisory.py trusted_verifiers.py trusted_verifiers_baseline.json teaching_verifier.py teaching_guard_baseline.json ./"
    assert copy in docker
    assert install in docker
    assert runtime_copy in docker
    assert docker.index(copy) < docker.index(install) < docker.index(runtime_copy)
    assert sum("pip install" in line and not line.lstrip().startswith("#") for line in docker) == 1
