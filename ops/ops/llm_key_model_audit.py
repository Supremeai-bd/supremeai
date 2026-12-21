"""বাংলা: Nightly LLM key/model evidence audit; routing বদলায় না, secret লেখে না।"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

__import__("sys").path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1])); sys.path.insert(0, str(__import__("lib.smart_common", fromlist=["ROOT"]).ROOT))  # noqa: E402 - smart_common বুটস্ট্র্যাপ

from apps.gateway.service.adaptive_routing import is_valid_secret, split_key_members
from apps.gateway.service.free_model_discovery import _extract_free_aggregator_model
from apps.gateway.service.free_route_policy import CATALOG_REQUIRED, EXCLUDED_MODELS, WEB_SLOT_PROVIDERS
from apps.gateway.service.pool import FederationSquad
from apps.gateway.service.providers.adapters import PROVIDER_CONFIGS

# বাংলা মন্তব্য: এগুলো operational safety budgets; provider quota/free entitlement-এর অনুমান নয়।
MAX_BODY = 4 * 1024 * 1024
MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}$")
BASES = {p: c["base_url"] for p, c in PROVIDER_CONFIGS.items() if p not in WEB_SLOT_PROVIDERS}
BASES.update(
    {
        "gemini": "https://generativelanguage.googleapis.com/v1beta",
        "anthropic": "https://api.anthropic.com/v1",
        "deepseek": "https://api.deepseek.com/v1",
        "together": "https://api.together.xyz/v1",
        "nvidia": "https://integrate.api.nvidia.com/v1",
        "moonshot": "https://api.moonshot.ai/v1",
        "xai": "https://api.x.ai/v1",
        "github_models": "https://models.github.ai",
        "cohere": "https://api.cohere.com/v1",
    }
)
PREFIXES = {p: list(v) for p, v in FederationSquad.PREFIX_MAP.items() if p not in WEB_SLOT_PROVIDERS}
PREFIXES.update(
    {
        "anthropic": ["ANTHROPIC_API_KEY"],
        "deepseek": ["DEEPSEEK_API_KEY"],
        "together": ["TOGETHER_API_KEY", "TOGETHER_AI_API_KEY"],
        "nvidia": ["NVIDIA_API_KEY"],
        "moonshot": ["MOONSHOT_API_KEY"],
        "xai": ["XAI_API_KEY"],
        "github_models": ["GITHUB_MODELS_API_KEY"],
        "ollama": ["OLLAMA_API_KEY"],
        "bai": ["BAI_API_KEY"],
        "bynara": ["BYNARA_API_KEY"],
        "routeme": ["ROUTEME_API_KEY"],
    }
)
# বাংলা মন্তব্য: public catalog 200 credential validity নয়; identity endpoint অথবা inference চাই।
APPROVED_HOSTS = frozenset(
    {
        "generativelanguage.googleapis.com",
        "api.anthropic.com",
        "api.deepseek.com",
        "api.together.xyz",
        "integrate.api.nvidia.com",
        "api.moonshot.ai",
        "api.x.ai",
        "models.github.ai",
        "api.cohere.com",
        "api.cohere.ai",
        "api.groq.com",
        "openrouter.ai",
        "api.kilo.ai",
        "ai-gateway.kilo.ai",
        "api.openai.com",
        "api.mistral.ai",
        "router.huggingface.co",
        "api.v0.dev",
        "api.perplexity.ai",
        "api.cerebras.ai",
        "api.sambanova.ai",
        "huggingface.co",
        "api.github.com",
        "app.infisical.com",
    }
)
IDENTITY_URLS = {
    "openrouter": "https://openrouter.ai/api/v1/auth/key",
    "huggingface": "https://huggingface.co/api/whoami-v2",
    "github_models": "https://api.github.com/user",
}
PUBLIC_CATALOGS = frozenset({"kilo", "openrouter", "huggingface", "nvidia", "github_models"})


@dataclass
class Credential:
    provider: str
    value: str = field(repr=False)
    refs: list[dict] = field(default_factory=list)
    result: dict = field(
        default_factory=lambda: {"credential_status": "unknown", "reason": "not_checked", "models": []}
    )

    def public(self) -> dict:
        return {"provider": self.provider, "slots": self.refs, **self.result}


def inventory(records: list[dict]) -> list[Credential]:
    rows: list[Credential] = []
    for item in records:
        name = item.get("secretKey", "")
        if not isinstance(name, str):
            continue
        provider = next(
            (
                p
                for p, prefixes in PREFIXES.items()
                if any(re.fullmatch(re.escape(prefix) + r"(?:S)?(?:_\d+)?", name, re.I) for prefix in prefixes)
            ),
            None,
        )
        if provider is None:
            continue
        for index, value in enumerate(split_key_members(str(item.get("secretValue") or "")), 1):
            ref = {"name": name, "path": item.get("secretPath") or "/", "member": index, "version": item.get("version")}
            existing = next((r for r in rows if r.provider == provider and r.value == value), None)
            if existing:
                if ref not in existing.refs:
                    existing.refs.append(ref)
            else:
                rows.append(Credential(provider, value, [ref]))
    return rows


async def request_json(client, method: str, url: str, *, headers: dict, body=None) -> tuple[int, Any]:
    # বাংলা মন্তব্য: redirect নয়, response-size bound; error body/URL/key কখনো log নয়।
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in APPROVED_HOSTS
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
    ):
        raise ValueError("unapproved_endpoint")
    async with client.stream(method, url, headers=headers, json=body, follow_redirects=False) as response:
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > MAX_BODY:
                raise ValueError("response_too_large")
        try:
            document = json.loads(data)
        except (ValueError, UnicodeError):
            document = None
        return response.status_code, document


def auth_status(status: int) -> str:
    return "valid" if status == 200 else "invalid" if status == 401 else "unknown"


def free_status(provider: str, item: dict) -> str:
    pricing = item.get("pricing")
    if isinstance(pricing, dict):
        try:
            amounts = [Decimal(str(v)) for v in pricing.values()]
            if any(v.is_finite() and v > 0 for v in amounts):
                return "catalog_priced"
        except InvalidOperation:
            pass
    if provider in CATALOG_REQUIRED and _extract_free_aggregator_model(item) and item["id"] not in EXCLUDED_MODELS:
        return "catalog_zero_priced"
    return "unknown"


def catalog_models(provider: str, document: dict) -> list[dict]:
    items = document.get("data", document.get("models", []))
    if not isinstance(items, list):
        raise ValueError("invalid_catalog")
    models: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        model = item.get("id") or item.get("name")
        if not isinstance(model, str) or not MODEL_ID.fullmatch(model) or ".." in model or model in EXCLUDED_MODELS:
            continue
        if provider == "gemini" and "generateContent" not in item.get("supportedGenerationMethods", []):
            continue
        status = free_status(provider, item)
        old = models.get(model)
        if old:
            # বাংলা মন্তব্য: duplicate record-এর যেকোনো conflicting/unknown price zero proof বাতিল করে।
            statuses = {old["free_status"], status}
            status = (
                "catalog_priced" if "catalog_priced" in statuses else "unknown" if "unknown" in statuses else status
            )
        models[model] = {
            "id": model,
            "free_status": status,
            "inference_status": "not_tested",
            "reason": "budget_or_policy",
        }
    return list(models.values())


def headers_for(row: Credential) -> dict:
    if row.provider == "gemini":
        return {"x-goog-api-key": row.value}
    if row.provider == "anthropic":
        return {"x-api-key": row.value, "anthropic-version": "2023-06-01"}
    return {"Authorization": f"Bearer {row.value}"}


async def inspect_key(client, row: Credential) -> None:
    p = row.provider
    if not is_valid_secret(row.value):
        row.result["reason"] = "empty_or_placeholder"
        return
    if p not in BASES:
        row.result["reason"] = "no_provider_adapter"
        return
    headers = headers_for(row)
    try:
        if p in IDENTITY_URLS:
            status, body = await request_json(client, "GET", IDENTITY_URLS[p], headers=headers)
            valid_body = isinstance(body, dict) and bool(
                body.get("data") if p == "openrouter" else body.get("id") or body.get("name")
            )
            row.result.update(
                credential_status=auth_status(status) if status != 200 or valid_body else "unknown",
                reason="identity_metadata",
                auth_http_status=status,
            )
            if row.result["credential_status"] == "invalid":
                return
        url = BASES[p].rstrip("/") + ("/catalog/models" if p == "github_models" else "/models")
        page = None
        all_models = []
        seen_pages = set()
        for _ in range(10):
            params = {}
            if p == "gemini":
                params = {"pageSize": 100, **({"pageToken": page} if page else {})}
            elif p == "anthropic":
                params = {"limit": 100, **({"after_id": page} if page else {})}
            elif p == "cohere":
                params = {"page_size": 100, **({"page_token": page} if page else {})}
            page_url = str(httpx.URL(url).copy_merge_params(params))
            status, body = await request_json(client, "GET", page_url, headers=headers)
            row.result["catalog_http_status"] = status
            if p not in PUBLIC_CATALOGS:
                row.result["credential_status"] = (
                    auth_status(status)
                    if status != 200
                    or isinstance(body, dict)
                    and isinstance(body.get("data", body.get("models")), list)
                    else "unknown"
                )
            if status != 200 or not isinstance(body, dict):
                row.result["reason"] = "catalog_unavailable"
                return
            models = catalog_models(p, body)
            if any(row.value in m["id"] for m in models):
                raise ValueError("unsafe_catalog")
            all_models.extend(models)
            page = (
                body.get("nextPageToken")
                if p == "gemini"
                else body.get("last_id")
                if p == "anthropic" and body.get("has_more")
                else body.get("next_page_token")
                if p == "cohere"
                else None
            )
            row.result["catalog_complete"] = not bool(page or body.get("has_more"))
            if not page:
                break
            if page in seen_pages:
                raise ValueError("pagination_cycle")
            seen_pages.add(page)
        row.result.update(
            models=all_models, reason="catalog_observed", catalog_observed_at=datetime.now(timezone.utc).isoformat()
        )
    except (httpx.HTTPError, ValueError, TypeError):
        row.result["reason"] = "metadata_inconclusive"


def smoke_request(row: Credential, model: str) -> tuple[str, dict]:
    p = row.provider
    base = BASES[p].rstrip("/")
    if p == "gemini":
        return base + "/" + (model if model.startswith("models/") else "models/" + model) + ":generateContent", {
            "contents": [{"parts": [{"text": "Reply OK."}]}],
            "generationConfig": {"maxOutputTokens": 8},
        }
    if p == "anthropic":
        return base + "/messages", {
            "model": model,
            "max_tokens": 8,
            "messages": [{"role": "user", "content": "Reply OK."}],
        }
    if p == "cohere":
        base = "https://api.cohere.ai/compatibility/v1"
    if p == "github_models":
        base += "/inference"
    body = {"model": model, "max_tokens": 8, "messages": [{"role": "user", "content": "Reply OK."}]}
    if p == "openrouter":
        body["provider"] = {"allow_fallbacks": False, "max_price": {"prompt": 0, "completion": 0, "request": 0}}
    return base + "/chat/completions", body


async def smoke(client, row: Credential, model: dict) -> None:
    model["checked_at"] = datetime.now(timezone.utc).isoformat()
    try:
        url, body = smoke_request(row, model["id"])
        status, document = await request_json(client, "POST", url, headers=headers_for(row), body=body)
        model["http_status"] = status
        error = document.get("error") if isinstance(document, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        content = False
        if isinstance(document, dict):
            for choice in document.get("choices", []) if isinstance(document.get("choices"), list) else []:
                content |= isinstance(choice, dict) and (
                    isinstance(choice.get("message"), dict) or isinstance(choice.get("text"), str)
                )
            if row.provider == "anthropic":
                content = isinstance(document.get("content"), list) and any(
                    isinstance(block, dict) and block.get("type") == "text" for block in document["content"]
                )
            if row.provider == "gemini":
                content = isinstance(document.get("candidates"), list) and any(
                    isinstance(candidate, dict) and isinstance(candidate.get("content"), dict)
                    for candidate in document["candidates"]
                )
        if status == 200 and content:
            model.update(inference_status="passed", reason="response_observed")
            row.result["credential_status"] = "valid"
        elif status == 401:
            if row.result["credential_status"] != "valid":
                row.result["credential_status"] = "invalid"
            model.update(inference_status="inconclusive", reason="inference_auth_rejected")
        elif status == 402:
            model.update(inference_status="payment_required", reason="payment_required")
        elif status in (400, 403, 404) and code in {
            "model_not_found",
            "model_not_supported",
            "model_access_denied",
            "unsupported_model",
        }:
            model.update(inference_status="explicitly_denied", reason="explicit_model_rejection")
        else:
            model.update(inference_status="inconclusive", reason="auth_quota_request_or_provider_error")
    except asyncio.CancelledError:
        model.update(inference_status="inconclusive", reason="audit_deadline")
        raise
    except (httpx.HTTPError, ValueError, TypeError):
        model.update(inference_status="inconclusive", reason="timeout_network_or_response_error")


async def sweep(rows, client, *, max_requests=80, max_models=4, day=0, progress=None, free_account_smoke=False) -> dict:
    limit = asyncio.Semaphore(4)

    async def inspect(row):
        async with limit:
            await inspect_key(client, row)

    await asyncio.gather(*(inspect(row) for row in rows))
    key_budget = min(max_requests, len(rows))
    offset = (day * key_budget) % len(rows) if rows else 0
    ordered = rows[offset:] + rows[:offset]
    queues = []
    for position, row in enumerate(ordered):
        models = [
            m
            for m in row.result["models"]
            if m["free_status"] != "catalog_priced"
            and (m["free_status"] == "catalog_zero_priced" or free_account_smoke)
            and (row.provider not in CATALOG_REQUIRED or m["free_status"] == "catalog_zero_priced")
        ]
        models.sort(key=lambda m: m["id"])
        if models:
            visit = day if max_requests >= len(rows) else (day * key_budget + position) // len(rows)
            offset = visit % len(models)
            models = models[offset:] + models[:offset]
        queues.append(models[:max_models] if row.result["credential_status"] != "invalid" else [])
    count = 0
    # বাংলা মন্তব্য: আগে প্রতিটি key-এর একটি model; কোনো একটি account পুরো nightly budget নেবে না।
    for round_index in range(max_models):
        for row, models in zip(ordered, queues):
            if count >= max_requests:
                break
            if round_index < len(models) and row.result["credential_status"] != "invalid":
                count += 1
                if progress is not None:
                    progress["inference_requests"] = count
                await smoke(client, row, models[round_index])
    return {"inference_requests": count, "keys": [r.public() for r in rows]}


async def fetch_inventory(client, sensitive=None) -> list[dict]:
    env = os.environ
    project = env.get("INFISICAL_PROJECT_ID") or env.get("INFISICAL_WORKSPACE_ID")
    if not project:
        raise ValueError("vault_project_missing")
    base = env.get("INFISICAL_API_URL") or "https://app.infisical.com"
    if base.rstrip("/") != "https://app.infisical.com":
        raise ValueError("vault_host_not_approved")
    base = base.rstrip("/")
    token = env.get("INFISICAL_TOKEN")
    if not token:
        if not env.get("INFISICAL_CLIENT_ID") or not env.get("INFISICAL_CLIENT_SECRET"):
            raise ValueError("vault_auth_missing")
        status, body = await request_json(
            client,
            "POST",
            base + "/api/v1/auth/universal-auth/login",
            headers={},
            body={
                "clientId": env.get("INFISICAL_CLIENT_ID"),
                "clientSecret": env.get("INFISICAL_CLIENT_SECRET"),
            },
        )
        token = body.get("accessToken") if status == 200 and isinstance(body, dict) else None
    if not token:
        raise ValueError("vault_auth_unavailable")
    if sensitive is not None:
        sensitive.extend(v for v in (token, env.get("INFISICAL_CLIENT_SECRET")) if v)
    url = str(
        httpx.URL(base + "/api/v3/secrets/raw").copy_merge_params(
            {
                "workspaceId": project,
                "environment": env.get("INFISICAL_ENV") or "prod",
                "secretPath": "/",
                "recursive": "true",
                "includeImports": "true",
            }
        )
    )
    status, body = await request_json(client, "GET", url, headers={"Authorization": "Bearer " + token})
    if status != 200 or not isinstance(body, dict) or not isinstance(body.get("secrets"), list):
        raise ValueError("vault_inventory_unavailable")

    def flatten(document):
        if not isinstance(document.get("secrets", []), list) or not isinstance(document.get("imports", []), list):
            raise ValueError("vault_inventory_shape")
        records = list(document.get("secrets", []))
        if any(not isinstance(record, dict) for record in records):
            raise ValueError("vault_record_shape")
        for imported in document.get("imports", []):
            if isinstance(imported, dict):
                for record in flatten(imported):
                    record.setdefault("secretPath", imported.get("secretPath") or "/")
                    records.append(record)
        return records

    return flatten(body)


def safe_json(report: dict, secret_values: list[str]) -> str:
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if any(value and (value in text or json.dumps(value, ensure_ascii=False)[1:-1] in text) for value in secret_values):
        raise ValueError("secret_material_in_report")
    return text


async def run(args) -> int:
    # বাংলা মন্তব্য: third-party HTTP logs বন্ধ; report-এ শুধু allowlisted evidence fields।
    logging.disable(logging.CRITICAL)
    report = {
        "schema_version": "llm-key-model-audit/1",
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "billing_assumption": "owner_asserted_free_accounts_without_payment_method"
        if args.free_account_smoke
        else "not_assumed",
        "probe_kind": "minimal_text_chat",
        "inventory_scope": {
            "environment": os.getenv("INFISICAL_ENV") or "prod",
            "path": "/",
            "recursive_requested": True,
            "imports_requested": True,
        },
        "routing_changed": False,
        "usable_for_route_authorization": False,
        "status": "incomplete",
        "keys": [],
        "inference_requests": 0,
        "budgets": {"requests": args.max_requests, "models_per_key": args.max_models, "deadline_s": args.deadline},
        "run_id": os.getenv("GITHUB_RUN_ID"),
        "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
        "commit": os.getenv("GITHUB_SHA"),
    }
    values = []
    rows = []
    progress = {"inference_requests": 0}
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client:
            records = await fetch_inventory(client, values)
            rows = inventory(records)
            report["vault_records_received"] = len(records)
            recognized = {ref["name"] for row in rows for ref in row.refs}
            report["unclassified_api_key_names"] = sorted(
                {
                    r.get("secretKey", "")
                    for r in records
                    if isinstance(r.get("secretKey"), str)
                    and re.fullmatch(r"[A-Z][A-Z0-9_]*_API_KEYS?(?:_\d+)?", r["secretKey"])
                    and r["secretKey"] not in recognized
                }
            )
            # বাংলা: probed credential/auth token-ই secret; model config/placeholder নয়।
            values.extend(r.value for r in rows if is_valid_secret(r.value))
            if not rows:
                raise ValueError("no_llm_credentials_discovered")
            day = datetime.now(timezone.utc).toordinal()
            report.update(
                await asyncio.wait_for(
                    sweep(
                        rows,
                        client,
                        max_requests=args.max_requests,
                        max_models=args.max_models,
                        day=day,
                        progress=progress,
                        free_account_smoke=args.free_account_smoke,
                    ),
                    timeout=args.deadline,
                )
            )
            report["status"] = (
                "complete"
                if (
                    all(r.result["reason"] == "catalog_observed" and r.result.get("catalog_complete") for r in rows)
                    and not report["unclassified_api_key_names"]
                )
                else "partial"
            )
    except asyncio.TimeoutError:
        report.update(reason="sweep_deadline", keys=[r.public() for r in rows])
    except Exception:  # বাংলা: unknown failure-ও incomplete/exit1; raw exception কখনো নয়।
        report.update(reason="vault_or_audit_unavailable", keys=[r.public() for r in rows])
    report.update(progress)
    report["coverage"] = {
        "catalog_observed": sum(r.result["reason"] == "catalog_observed" for r in rows),
        "models_listed": sum(len(r.result["models"]) for r in rows),
        "models_tested": sum(m["inference_status"] != "not_tested" for r in rows for m in r.result["models"]),
        "adapters_missing": sum(r.result["reason"] == "no_provider_adapter" for r in rows),
    }
    report["unique_credentials"] = len(rows)
    report["key_slots"] = sum(len(r.refs) for r in rows)
    try:
        text = safe_json(report, values)
    except ValueError:
        text = json.dumps(
            {"schema_version": "llm-key-model-audit/1", "status": "failed", "reason": "secret_safety_check"}
        )
        report["status"] = "failed"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text + "\n", encoding="utf-8")
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as f:
            f.write(
                "\n## Nightly LLM key/model audit\n\nSecret-free JSON artifact দেখুন; catalog visibility ≠ inference access ≠ free entitlement।\n"
            )
            f.write(f"\nStatus: {report['status']}. Raw key/prompt/response সংরক্ষিত নয়; routing অপরিবর্তিত।\n")
            f.write(
                f"\nUnique credentials: {len(rows)}; model rows: {report['coverage']['models_listed']}; inference attempts: {report['inference_requests']}.\n"
            )
            for verdict in ("valid", "invalid", "unknown"):
                f.write(f"- Credential {verdict}: {sum(r.result['credential_status'] == verdict for r in rows)}\n")
    print("LLM audit: " + report["status"] + "; report written (no credentials logged).")
    return 0 if report["status"] in ("complete", "partial") else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("ci-reports/llm-key-model-audit.json"))
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--max-requests", type=int, default=80)
    parser.add_argument("--max-models", type=int, default=4)
    parser.add_argument("--deadline", type=int, default=240)
    parser.add_argument(
        "--free-account-smoke",
        action="store_true",
        help="বাংলা: owner-confirmed no-payment free accounts-এ unknown-price native model test অনুমোদন",
    )
    args = parser.parse_args()
    if not (0 <= args.max_requests <= 500 and 0 <= args.max_models <= 20 and 1 <= args.deadline <= 360):
        parser.error("operational budget outside safety bounds")
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
