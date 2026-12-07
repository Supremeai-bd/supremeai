"""বাংলা: nightly audit কৃত্রিম key/mock HTTP ছাড়া live provider-এ যাবে না।"""

import json

import httpx
import pytest

from scripts.ops import llm_key_model_audit as audit

KEY = "fixture-audit-provider-secret"


def test_inventory_keeps_all_members_aliases_and_unknown_adapters():
    rows = audit.inventory(
        [
            {
                "secretKey": "GROQ_API_KEY",
                "secretValue": f"{KEY}, fixture-second-secret",
            },
            {"secretKey": "GROQ_API_KEY_2", "secretValue": KEY},
            {"secretKey": "HF_TOKEN", "secretValue": "fixture-hf-token"},
            {"secretKey": "BAI_API_KEY", "secretValue": "fixture-bai-token"},
            {
                "secretKey": "GROQ_API_KEY_DEPLOYMENT_MONITOR",
                "secretValue": "fixture-monitor-token",
            },
            {"secretKey": "DATABASE_URL", "secretValue": "fixture-database-secret"},
        ]
    )
    assert len(rows) == 4
    assert len(rows[0].refs) == 2
    assert {r.provider for r in rows} == {"groq", "huggingface", "bai"}
    assert all("fixture" not in json.dumps(r.public()) for r in rows)


@pytest.mark.parametrize(
    "status,expected",
    [
        (200, "valid"),
        (401, "invalid"),
        (403, "unknown"),
        (429, "unknown"),
        (500, "unknown"),
    ],
)
def test_auth_status_is_fail_honest(status, expected):
    assert audit.auth_status(status) == expected


@pytest.mark.parametrize(
    "pricing,expected",
    [
        ({"prompt": "0", "completion": "0"}, "catalog_zero_priced"),
        ({"prompt": "0", "completion": "0.01"}, "catalog_priced"),
        ({"prompt": "0"}, "unknown"),
        ({"prompt": "0", "completion": "0", "request": "1"}, "catalog_priced"),
        ({"prompt": "0", "completion": "0", "image": None}, "unknown"),
    ],
)
def test_aggregator_price_proof(pricing, expected):
    assert (
        audit.free_status("openrouter", {"id": "vendor/model:free", "pricing": pricing})
        == expected
    )


def test_non_free_slug_and_conflicting_prices_never_prove_free():
    assert (
        audit.free_status(
            "kilo", {"id": "auto", "pricing": {"prompt": "0", "completion": "0"}}
        )
        == "unknown"
    )
    rows = audit.catalog_models(
        "openrouter",
        {
            "data": [
                {
                    "id": "vendor/model:free",
                    "pricing": {"prompt": "0", "completion": "0"},
                },
                {
                    "id": "vendor/model:free",
                    "pricing": {"prompt": "1", "completion": "0"},
                },
            ]
        },
    )
    assert rows[0]["free_status"] == "catalog_priced"


@pytest.mark.asyncio
async def test_catalog_success_alone_does_not_validate_public_kilo_key():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "vendor/model:free",
                        "pricing": {"prompt": "0", "completion": "0"},
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        row = audit.inventory([{"secretKey": "KILO_API_KEY", "secretValue": KEY}])[0]
        await audit.inspect_key(client, row)
    assert row.result["credential_status"] == "unknown"
    assert row.result["models"][0]["inference_status"] == "not_tested"


@pytest.mark.asyncio
async def test_bounded_smoke_no_paid_fallback_and_no_response_content_retained():
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/auth/key"):
            return httpx.Response(200, json={"data": {"is_free_tier": True}})
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "vendor/free:free",
                            "pricing": {"prompt": "0", "completion": "0"},
                        },
                        {
                            "id": "vendor/paid",
                            "pricing": {"prompt": "1", "completion": "1"},
                        },
                    ]
                },
            )
        body = json.loads(request.content)
        assert body["model"] == "vendor/free:free"
        assert body["max_tokens"] == 8
        assert body.get("provider", {}).get("allow_fallbacks") is False
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "private generated text"}}]}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rows = audit.inventory(
            [{"secretKey": "OPENROUTER_API_KEY", "secretValue": KEY}]
        )
        report = await audit.sweep(
            rows, client, max_requests=1, max_models=4, day=1, free_account_smoke=True
        )
    assert report["inference_requests"] == 1
    assert sum(r.method == "POST" for r in requests) == 1
    assert rows[0].result["models"][0]["inference_status"] == "passed"
    text = audit.safe_json(report, [KEY])
    assert KEY not in text and "private generated text" not in text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,code,expected",
    [
        (404, "model_not_found", "explicitly_denied"),
        (403, "model_access_denied", "explicitly_denied"),
        (403, "", "inconclusive"),
        (429, "", "inconclusive"),
        (400, "invalid_request_error", "inconclusive"),
        (402, "", "payment_required"),
        (200, "", "inconclusive"),
    ],
)
async def test_inference_classification(status, code, expected):
    def handler(request):
        return httpx.Response(status, json={"error": {"code": code}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        row = audit.inventory([{"secretKey": "GROQ_API_KEY", "secretValue": KEY}])[0]
        model = {
            "id": "fixture-model",
            "free_status": "unknown",
            "inference_status": "not_tested",
        }
        await audit.smoke(client, row, model)
    assert model["inference_status"] == expected


def test_secret_echo_prevents_report_serialization():
    with pytest.raises(ValueError, match="secret_material"):
        audit.safe_json({"id": KEY}, [KEY])


@pytest.mark.asyncio
async def test_unknown_provider_is_reported_not_silently_ignored():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("no request allowed"))
    ) as client:
        rows = audit.inventory([{"secretKey": "BAI_API_KEY", "secretValue": KEY}])
        report = await audit.sweep(
            rows, client, max_requests=1, max_models=4, day=1, free_account_smoke=True
        )
    assert report["keys"][0]["reason"] == "no_provider_adapter"
    assert report["inference_requests"] == 0


@pytest.mark.asyncio
async def test_budget_spreads_over_keys_and_rotates_next_night():
    seen = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(
                200, json={"data": [{"id": "fixture-a"}, {"id": "fixture-b"}]}
            )
        seen.append(request.headers["Authorization"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    records = [
        {
            "secretKey": "GROQ_API_KEYS",
            "secretValue": KEY + ",fixture-other-audit-secret",
        }
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        report = await audit.sweep(
            audit.inventory(records),
            client,
            max_requests=2,
            max_models=2,
            free_account_smoke=True,
            day=0,
        )
        assert len(set(seen)) == 2
        assert report["inference_requests"] == 2
        seen.clear()
        await audit.sweep(
            audit.inventory(records),
            client,
            max_requests=1,
            max_models=2,
            free_account_smoke=True,
            day=0,
        )
        first = seen[-1]
        await audit.sweep(
            audit.inventory(records),
            client,
            max_requests=1,
            max_models=2,
            free_account_smoke=True,
            day=1,
        )
        assert seen[-1] != first


@pytest.mark.asyncio
async def test_unconfirmed_aggregator_price_never_triggers_inference():
    def handler(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"data": [{"id": "vendor/unproven:free"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rows = audit.inventory([{"secretKey": "KILO_API_KEY", "secretValue": KEY}])
        report = await audit.sweep(rows, client, max_requests=10, max_models=4)
    assert report["inference_requests"] == 0
    assert report["keys"][0]["models"][0]["inference_status"] == "not_tested"


@pytest.mark.asyncio
async def test_native_pagination_and_non_chat_models():
    def handler(request):
        second = request.url.params.get("pageToken") == "next-fixture-page"
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "models/fixture-second"
                        if second
                        else "models/fixture-first",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/fixture-embedding",
                        "supportedGenerationMethods": ["embedContent"],
                    },
                ],
                **({} if second else {"nextPageToken": "next-fixture-page"}),
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        row = audit.inventory([{"secretKey": "GEMINI_API_KEY", "secretValue": KEY}])[0]
        await audit.inspect_key(client, row)
    assert row.result["catalog_complete"] is True
    assert len(row.result["models"]) == 2
    assert row.result["credential_status"] == "valid"


@pytest.mark.asyncio
async def test_recursive_vault_request_and_imported_secrets(monkeypatch):
    monkeypatch.setenv("INFISICAL_TOKEN", "fixture-vault-auth-token")
    monkeypatch.setenv("INFISICAL_PROJECT_ID", "fixture-project")
    monkeypatch.delenv("INFISICAL_API_URL", raising=False)
    sensitive = []

    def handler(request):
        assert request.url.params["recursive"] == "true"
        assert request.url.params["includeImports"] == "true"
        assert "fixture-vault-auth-token" not in str(request.url)
        return httpx.Response(
            200,
            json={
                "secrets": [],
                "imports": [
                    {
                        "secretPath": "/providers",
                        "secrets": [{"secretKey": "GROQ_API_KEY", "secretValue": KEY}],
                    }
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        records = await audit.fetch_inventory(client, sensitive)
    assert records[0]["secretPath"] == "/providers"
    assert "fixture-vault-auth-token" in sensitive


@pytest.mark.asyncio
async def test_unapproved_endpoint_never_receives_credentials():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("no network request"))
    ) as client:
        with pytest.raises(ValueError, match="unapproved_endpoint"):
            await audit.request_json(
                client,
                "GET",
                "https://untrusted.invalid/models",
                headers={"Authorization": KEY},
            )


@pytest.mark.asyncio
async def test_success_status_with_malformed_catalog_does_not_validate_key():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"data": "unexpected"})
        )
    ) as client:
        row = audit.inventory([{"secretKey": "GROQ_API_KEY", "secretValue": KEY}])[0]
        await audit.inspect_key(client, row)
    assert row.result["credential_status"] == "unknown"
    assert row.result["reason"] == "metadata_inconclusive"


@pytest.mark.asyncio
async def test_deadline_preserves_partial_evidence_and_attempt_count(
    monkeypatch, tmp_path
):
    import asyncio
    import logging
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    async def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "fixture-model"}]})
        await asyncio.Event().wait()

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(audit.httpx, "AsyncClient", lambda **_: client)
    monkeypatch.setattr(
        audit,
        "fetch_inventory",
        AsyncMock(return_value=[{"secretKey": "GROQ_API_KEY", "secretValue": KEY}]),
    )
    output = tmp_path / "report.json"
    previous = logging.root.manager.disable
    try:
        code = await audit.run(
            SimpleNamespace(
                output=output,
                summary=None,
                max_requests=1,
                max_models=1,
                free_account_smoke=True,
                deadline=0.01,
            )
        )
    finally:
        logging.disable(previous)
    report = json.loads(output.read_text())
    assert code == 1
    assert report["status"] == "incomplete"
    assert report["inference_requests"] == 1
    assert report["keys"][0]["models"][0]["reason"] == "audit_deadline"
    assert KEY not in output.read_text()


def test_secret_with_json_escaping_is_also_blocked():
    value = 'fixture-audit-"secret"'
    with pytest.raises(ValueError, match="secret_material"):
        audit.safe_json({"id": value}, [value])


@pytest.mark.asyncio
async def test_small_budget_eventually_covers_each_key_model_pair():
    pairs = set()

    def handler(request):
        if request.method == "GET":
            return httpx.Response(
                200, json={"data": [{"id": "fixture-a"}, {"id": "fixture-b"}]}
            )
        pairs.add(
            (request.headers["Authorization"], json.loads(request.content)["model"])
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    records = [
        {
            "secretKey": "GROQ_API_KEYS",
            "secretValue": KEY + ",fixture-other-audit-secret",
        }
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        for day in range(4):
            await audit.sweep(
                audit.inventory(records),
                client,
                max_requests=1,
                max_models=1,
                free_account_smoke=True,
                day=day,
            )
    assert len(pairs) == 4


@pytest.mark.asyncio
async def test_kilo_explicit_auth_rejection_stops_later_models_on_that_key():
    posted = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": f"vendor/{m}:free",
                            "pricing": {"prompt": "0", "completion": "0"},
                        }
                        for m in ("a", "b")
                    ]
                },
            )
        posted.append(request)
        return httpx.Response(401, json={"error": {"code": "auth_rejected"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        report = await audit.sweep(
            audit.inventory([{"secretKey": "KILO_API_KEY", "secretValue": KEY}]),
            client,
            max_requests=2,
            max_models=2,
        )
    assert len(posted) == 1
    assert report["keys"][0]["credential_status"] == "invalid"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("extra", "expected_status"),
    [
        ([], "complete"),
        ([{"secretKey": "GROQ_MODEL", "secretValue": "fixture-model"}], "complete"),
        ([{"secretKey": "OPENAI_API_KEY", "secretValue": "placeholder"}], "partial"),
    ],
)
async def test_successful_report_keeps_history_evidence_without_claiming_free(
    monkeypatch, tmp_path, extra, expected_status
):
    import logging
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "fixture-model"}]})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "private generated result"}}]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(audit.httpx, "AsyncClient", lambda **_: client)
    monkeypatch.setattr(
        audit,
        "fetch_inventory",
        AsyncMock(
            return_value=[
                {"secretKey": "GROQ_API_KEY", "secretValue": KEY, "version": 2}
            ]
            + extra
        ),
    )
    output = tmp_path / "report.json"
    summary = tmp_path / "summary.txt"
    previous = logging.root.manager.disable
    try:
        code = await audit.run(
            SimpleNamespace(
                output=output,
                summary=summary,
                max_requests=1,
                max_models=1,
                free_account_smoke=True,
                deadline=1,
            )
        )
    finally:
        logging.disable(previous)
    report = json.loads(output.read_text())
    assert code == 0 and report["status"] == expected_status
    assert report["schema_version"] == "llm-key-model-audit/1"
    assert report["routing_changed"] is False
    assert report["usable_for_route_authorization"] is False
    assert report["keys"][0]["slots"][0]["version"] == 2
    assert report["coverage"]["models_tested"] == 1
    model = report["keys"][0]["models"][0]
    assert model["inference_status"] == "passed"
    assert model["free_status"] == "unknown"
    assert model["checked_at"] and report["checked_at"]
    assert KEY not in output.read_text() + summary.read_text()
    assert "private generated result" not in output.read_text()


@pytest.mark.asyncio
async def test_unknown_native_pricing_requires_explicit_free_account_consent():
    def handler(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"data": [{"id": "fixture-model"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        report = await audit.sweep(
            audit.inventory([{"secretKey": "GROQ_API_KEY", "secretValue": KEY}]),
            client,
            max_requests=1,
            max_models=1,
        )
    assert report["inference_requests"] == 0
