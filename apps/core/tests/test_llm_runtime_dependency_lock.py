"""Regression: the production core image must ship the LLM gateway's runtime.

Production evidence (2026-12-06, golden eval run 47695287655, 0/100): every chat
call recorded a learning_events row with latency 0 ms and fingerprint
sha256("ModuleNotFoundError:/opt/core/llm/providers/cloud_adapter.py:_get_litellm:"
"No module named 'litellm'") for gemini, kilo and openrouter alike. litellm was
declared in core/pyproject.toml but absent from core/requirements.lock — the
file core/Dockerfile actually installs — so the gateway could never call a
provider and chat answered the canned apology. The import is lazy, so neither
boot nor /health noticed.
"""

from __future__ import annotations

import re
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]


def _lock_names() -> dict[str, str]:
    names: dict[str, str] = {}
    for line in (CORE / "requirements.lock").read_text(encoding="utf-8").splitlines():
        spec = line.split("#", 1)[0].split(";", 1)[0].strip()
        if "==" in spec:
            name, version = spec.split("==", 1)
            names[re.sub(r"[-_.]+", "-", name.strip().lower())] = version.strip()
    return names


def test_litellm_is_pinned_in_the_lock_the_image_installs():
    dockerfile = (CORE / "Dockerfile").read_text(encoding="utf-8")
    assert "pip install --no-cache-dir -r requirements.lock" in dockerfile
    assert "litellm" in _lock_names(), "core/requirements.lock must pin litellm (chat completion path)"


def test_litellm_is_declared_in_requirements_txt():
    text = (CORE / "requirements.txt").read_text(encoding="utf-8")
    assert re.search(r"^litellm\b", text, flags=re.MULTILINE)


def test_image_build_fails_fast_without_litellm():
    dockerfile = (CORE / "Dockerfile").read_text(encoding="utf-8")
    check = next(line for line in dockerfile.splitlines() if "Runtime dependencies available" in line)
    assert re.search(r"\blitellm\b", check), "the build-time import check must cover litellm"


def test_cloud_adapter_still_imports_litellm():
    # If the gateway ever stops needing litellm, drop this file together with the pin.
    source = (CORE / "llm" / "providers" / "cloud_adapter.py").read_text(encoding="utf-8")
    assert "import litellm" in source


def test_litellm_transitive_requirements_are_pinned():
    # The lock is a closed set: litellm's own runtime requirements must be
    # pinned too, otherwise pip resolves them unpinned at image build time.
    lock = _lock_names()
    for dep in (
        "openai", "tiktoken", "tokenizers", "huggingface-hub", "jinja2", "jsonschema",
        "importlib-metadata", "fastuuid", "filelock", "click", "httpx", "aiohttp",
        "pydantic", "pydantic-settings", "python-dotenv", "pyyaml", "boto3", "certifi",
    ):
        assert dep in lock, f"{dep} (litellm runtime requirement) missing from core/requirements.lock"
