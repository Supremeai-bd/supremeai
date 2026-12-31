"""Phase 5: Gateway ও Browser-এর runtime boundary executable inventory।

# বাংলা মন্তব্য (#2567/#2570 post-): folder mapping এখনো proposal নয় — gateway/
# browser/ core/ সব `apps/`-এ সরে গেছে। এই টেস্টগুলো বর্তমান Docker context,
# entrypoint, non-root boundary ও URL-policy parity-কে lock করে — ভবিষ্যৎ
# move-এ এগুলোই acceptance contract।
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SERVICES = {
    service["name"]: service
    for service in yaml.safe_load((ROOT / "render.yaml").read_text())["services"]
}


def test_render_pins_gateway_and_browser_contexts():
    gateway = SERVICES["supremeai-api-blue"]
    assert gateway["dockerfilePath"] == "apps/gateway/Dockerfile"
    assert gateway["dockerContext"] == "."
    assert gateway["healthCheckPath"] == "/healthz"

    # বাংলা মন্তব্য (2026-12-31, #3160/#3161 ফল-সমরেখণ): browser-এন্ট্রি এখন যাচাইকৃত-কার্যরত
    # লাইভ সেটআপের আকৃতি মিরর করে — rootDir-এর ভেতরে Dockerfile + context রুট
    # (আগের apps/browser/Dockerfile+apps/browser বানান কার্যকর হলেও লাইভের সাথে
    # অমিল ছিল, তাই check_render_config_drift প্রতি রানে ভুয়া DRIFT দিত)।
    browser = SERVICES["supremeai-browser-live"]
    assert browser["rootDir"] == "apps/browser"
    assert browser["dockerfilePath"] == "./Dockerfile"
    assert browser["dockerContext"] == "."
    assert browser["healthCheckPath"] == "/health"


def test_gateway_image_ships_core_and_bootstrap():
    dockerfile = (ROOT / "apps/gateway/Dockerfile").read_text()
    assert "COPY apps/gateway/requirements.lock" in dockerfile
    assert re.search(r"COPY --chown=supremeai:supremeai apps/core/ core/", dockerfile)
    assert re.search(r"COPY --chown=supremeai:supremeai apps/gateway/ gateway/", dockerfile)
    assert "ops/runtime/infisical_bootstrap.py" in dockerfile
    assert "USER supremeai" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "gateway.service.app:app" in dockerfile
    assert (ROOT / "ops/runtime/infisical_bootstrap.py").is_file()


def test_browser_image_stays_flat_nonroot_and_separate():
    dockerfile = (ROOT / "apps/browser/Dockerfile").read_text()
    assert re.search(r"COPY --chown=supremeai:supremeai \*\.py \./", dockerfile)
    assert "uvicorn main:app" in dockerfile
    assert "USER supremeai" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "/health" in dockerfile
    # বাংলা মন্তব্য: Browser আলাদা thin image; gateway-এর মতো core/ ship করা উচিত নয়।
    assert not re.search(r"COPY .*core/ core/", dockerfile)


def test_gateway_core_imports_are_covered_by_its_image():
    importers = [
        path
        for path in (ROOT / "apps/gateway").rglob("*.py")
        if re.search(r"^\s*from core\.", path.read_text(errors="ignore"), re.MULTILINE)
    ]
    assert len(importers) >= 10
    assert "COPY --chown=supremeai:supremeai apps/core/ core/" in (
        ROOT / "apps/gateway/Dockerfile"
    ).read_text()


def test_boot_entrypoints_exist_and_export_app():
    gateway_app = ROOT / "apps/gateway/service/app.py"
    browser_main = ROOT / "apps/browser/main.py"
    assert gateway_app.is_file() and browser_main.is_file()
    assert re.search(r"^app\s*=", gateway_app.read_text(), re.MULTILINE)
    assert re.search(r"from server import .*\bapp\b", browser_main.read_text())


def test_browser_flat_boot_modules_are_present_in_context():
    required = {
        "main.py",
        "server.py",
        "surface_controls.py",
        "request_models.py",
        "live_cast.py",
        "security.py",
        "browser_agent.py",
        "web_scraper.py",
    }
    missing = sorted(name for name in required if not (ROOT / "apps/browser" / name).is_file())
    assert not missing, f"browser flat boot contract broken: {missing}"
    main = (ROOT / "apps/browser/main.py").read_text()
    assert "from server import" in main
    assert "from live_cast import" in main


def test_browser_and_core_url_policy_stay_identical():
    browser_policy = (ROOT / "apps/browser/url_policy.py").read_bytes()
    core_policy = (ROOT / "apps/core/url_policy.py").read_bytes()
    assert browser_policy == core_policy, (
        "URL policy divergence: browser thin image ও core copy আলাদা হলে SSRF "
        "verdict দুই runtime-এ ভিন্ন হবে"
    )


def test_gateway_lock_excludes_dev_only_sqlglot_and_nightly_pins_it():
    # বাংলা: sqlglot কেবল core/tests/models/test_ai_memory_schema_contract.py-এর dev-dep;
    # gateway runtime lock-এ থাকলে production Docker ইমেজে যেত ও uv lock-coverage ভাঙত।
    gateway_lock = (ROOT / "apps/gateway/requirements.lock").read_text(encoding="utf-8")
    assert not re.search(r"(?mi)^sqlglot\b", gateway_lock)
    nightly = yaml.safe_load((ROOT / ".github/workflows/_nightly-tests.yml").read_text(encoding="utf-8"))
    runs = "\n".join(
        step.get("run", "") for step in nightly["jobs"]["full-suite-ratchet"]["steps"]
    )
    assert "sqlglot==27.29.0" in runs
