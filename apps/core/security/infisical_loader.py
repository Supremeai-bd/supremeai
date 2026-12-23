"""Single Source of Truth (SSOT) Infisical Secret Loader for SupremeAI.

Bypasses vendor blind-index SDK bug (issue #434, #478) using direct REST API (/api/v3/secrets/raw)
with universal-auth token login, workspace slug/id resolution, and fail-closed handling.
"""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.parse
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_INFISICAL_API = "https://app.infisical.com"
DEFAULT_TIMEOUT = 10


def request_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Perform hermetic HTTP JSON request without third-party dependencies."""
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def resolve_infisical_token(
    api_base: str = DEFAULT_INFISICAL_API,
    token: str | None = None,
    client_id: str | None = None,
    client_secret: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> str | None:
    """Resolve an Infisical auth token directly or via Universal Auth login."""
    if token:
        return token
    cid = client_id or os.environ.get("INFISICAL_CLIENT_ID")
    csec = client_secret or os.environ.get("INFISICAL_CLIENT_SECRET")
    if not cid or not csec:
        return None

    try:
        res = request_json(
            f"{api_base}/api/v1/auth/universal-auth/login",
            method="POST",
            payload={"clientId": cid, "clientSecret": csec},
            timeout=timeout,
        )
        return res.get("accessToken")
    except Exception as exc:
        logger.warning(f"Infisical universal-auth login failed: {exc}")
        return None


def resolve_workspace_id(
    workspace_or_slug: str,
    token: str,
    api_base: str = DEFAULT_INFISICAL_API,
    timeout: int = DEFAULT_TIMEOUT,
) -> str:
    """Resolve workspace slug or id to canonical workspaceId."""
    try:
        ws_res = request_json(f"{api_base}/api/v1/workspace", token=token, timeout=timeout)
        for ws in ws_res.get("workspaces", []):
            if ws.get("id") == workspace_or_slug or ws.get("slug") == workspace_or_slug:
                return ws.get("id")
    except Exception as exc:
        logger.debug(f"Unable to resolve Infisical workspace '{workspace_or_slug}': {exc}")
    return workspace_or_slug


def fetch_raw_infisical_secrets(
    *,
    project_id: str | None = None,
    environment: str | None = None,
    secret_path: str = "/",
    token: str | None = None,
    client_id: str | None = None,
    client_secret: str | None = None,
    api_url: str | None = None,
    timeout: int | None = None,
) -> dict[str, str]:
    """Fetch all secrets via Infisical raw REST API (/api/v3/secrets/raw).

    Single source of truth for both boot-time container execution and runtime vault.
    """
    project = (
        project_id
        or os.environ.get("INFISICAL_PROJECT_ID")
        or (
            "92aa20c4-aef5-4e33-82bd-efb06058aaf0"
            if os.environ.get("INFISICAL_PROJECT_SLUG") == "supreme-ai-p-n-fr"
            else os.environ.get("INFISICAL_PROJECT_SLUG")
        )
        or "92aa20c4-aef5-4e33-82bd-efb06058aaf0"
    )
    if not project:
        return {}

    env = environment or os.environ.get("INFISICAL_ENV") or "prod"
    path = secret_path or os.environ.get("INFISICAL_SECRET_PATH") or "/"
    api_base = (api_url or os.environ.get("INFISICAL_API_URL") or DEFAULT_INFISICAL_API).rstrip("/")
    call_timeout = timeout or int(os.environ.get("INFISICAL_TIMEOUT") or DEFAULT_TIMEOUT)

    auth_token = resolve_infisical_token(
        api_base=api_base,
        token=token or os.environ.get("INFISICAL_TOKEN"),
        client_id=client_id,
        client_secret=client_secret,
        timeout=call_timeout,
    )
    if not auth_token:
        return {}

    workspace_id = resolve_workspace_id(project, auth_token, api_base=api_base, timeout=call_timeout)

    query = urllib.parse.urlencode({"workspaceId": workspace_id, "environment": env, "secretPath": path})
    try:
        response = request_json(
            f"{api_base}/api/v3/secrets/raw?{query}",
            token=auth_token,
            timeout=call_timeout,
        )
    except Exception as exc:
        logger.warning(f"Raw Infisical secrets fetch failed: {exc}")
        return {}

    secrets: dict[str, str] = {}
    for item in response.get("secrets", []):
        key = item.get("secretKey")
        value = item.get("secretValue")
        if key and value is not None:
            secrets[key] = str(value)
    return secrets


# LLM provider credentials the core gateway reads from the process env
# (core/llm/llm_gateway/registry.py: settings attr + ${PROVIDER}_API_KEY[_N]).
# ONLY these names are hydrated, and Infisical (the secret SSOT) wins for them.
# Nothing else is copied: the first version also gap-filled every other name,
# which switched on ORIGIN_VERIFY_KEY → OriginShield 403'd every direct call
# (eval-bot signin 403, 2026-12-06 21:14 UTC). Behaviour flags and security
# switches must stay owned by the container env.
LLM_PROVIDER_PREFIXES = (
    "ANTHROPIC", "CEREBRAS", "COHERE", "DEEPSEEK", "GEMINI", "GITHUB_MODELS", "GOOGLE",
    "GROQ", "HF", "HUGGINGFACE", "KILO", "MISTRAL", "MOONSHOT", "NVIDIA", "OLLAMA",
    "OPENAI", "OPENROUTER", "TOGETHER", "V0",
)
_LLM_KEY_RE = re.compile(r"^(?:%s)_API_KEYS?(?:_\d{1,2})?$" % "|".join(LLM_PROVIDER_PREFIXES))


def is_llm_provider_key(name: str) -> bool:
    return bool(_LLM_KEY_RE.match(name or ""))


LAST_HYDRATION: dict[str, Any] | None = None


def hydrate_environ(environ=None, fetch=None) -> dict[str, Any]:
    """Load Infisical secrets into the process env at core boot (non-fatal); see _hydrate."""
    return _record(_hydrate(environ, fetch))


def _hydrate(environ=None, fetch=None) -> dict[str, Any]:
    """Load Infisical secrets into the process env at core boot (non-fatal).

    Production evidence (2026-12-06, after litellm shipped): every kilo /
    openrouter call failed ``auth`` — core/Dockerfile runs ``python main.py``
    without the Infisical bootstrap the gateway image uses, so the provider keys
    held in Infisical never reached the core process.

    Returns a summary with COUNTS only — never names' values.
    """
    env = os.environ if environ is None else environ
    summary: dict[str, Any] = {"status": "skipped", "loaded": 0, "filled": 0, "provider_keys": 0}
    if env.get("PYTEST_CURRENT_TEST"):
        summary["reason"] = "test environment"
        return summary
    if not env.get("INFISICAL_TOKEN") and not (env.get("INFISICAL_CLIENT_ID") and env.get("INFISICAL_CLIENT_SECRET")):
        summary["reason"] = "no Infisical credentials in the container env"
        return summary
    fetcher = fetch or fetch_raw_infisical_secrets
    try:
        secrets = fetcher(
            token=env.get("INFISICAL_TOKEN"),
            client_id=env.get("INFISICAL_CLIENT_ID"),
            client_secret=env.get("INFISICAL_CLIENT_SECRET"),
        )
    except Exception as exc:  # boot must not die on a vault hiccup
        logger.warning("infisical: secret load failed (boot continues): %s", exc)
        summary.update(status="failed", reason=type(exc).__name__)
        return summary
    if not secrets:
        summary.update(status="empty", reason="Infisical returned no secrets")
        return summary
    provider = 0
    for name, value in secrets.items():
        if not name or value is None or str(value) == "" or not is_llm_provider_key(name):
            continue
        env[name] = str(value)
        provider += 1
    summary.update(status="ok", loaded=len(secrets), filled=0, provider_keys=provider)
    return summary


def _record(summary: dict[str, Any]) -> dict[str, Any]:
    global LAST_HYDRATION
    LAST_HYDRATION = dict(summary)
    return summary


__all__ = [
    "DEFAULT_INFISICAL_API",
    "DEFAULT_TIMEOUT",
    "LLM_PROVIDER_PREFIXES",
    "fetch_raw_infisical_secrets",
    "hydrate_environ",
    "is_llm_provider_key",
    "request_json",
    "resolve_infisical_token",
    "resolve_workspace_id",
]
