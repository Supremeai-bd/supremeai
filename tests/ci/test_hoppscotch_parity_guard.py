"""#1922: committed artifacts and intentional semantic/coverage drift probes."""

import copy
import json

import pytest
import yaml

from scripts.ci import hoppscotch_parity_guard as guard


@pytest.fixture
def tree(tmp_path):
    spec = {
        "openapi": "3.1.0",
        "paths": {
            "/v1/test": {"post": {"security": [], "requestBody": {"required": True}}}
        },
        "components": {"schemas": {"Example": {"type": ["string", "null"]}}},
    }
    collection = {
        "folders": [
            {"requests": [{"method": "POST", "endpoint": "<<baseUrl>>/v1/test"}]}
        ]
    }
    for path, value in [
        (guard.SPEC, spec),
        (guard.EXPORT, spec),
        (guard.COLLECTION, collection),
    ]:
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            yaml.safe_dump(value) if path == guard.SPEC else json.dumps(value)
        )
    return tmp_path


def mutate_export(tree, change):
    path = tree / guard.EXPORT
    value = json.loads(path.read_text())
    change(value)
    path.write_text(json.dumps(value))


def test_committed_artifacts_are_in_sync_and_covered():
    assert guard.check() == []


def test_equal_tree_passes_and_check_does_not_write(tree):
    before = {p: p.read_bytes() for p in tree.rglob("*") if p.is_file()}
    assert guard.main(["--check", "--root", str(tree)]) == 0
    assert before == {p: p.read_bytes() for p in tree.rglob("*") if p.is_file()}


@pytest.mark.parametrize("kind", ["path", "schema", "security", "required_type"])
def test_semantic_drift_fails_even_if_route_names_match(tree, kind):
    def change(value):
        if kind == "path":
            value["paths"].clear()
        elif kind == "schema":
            value["components"]["schemas"]["Example"]["type"] = "string"
        elif kind == "security":
            value["paths"]["/v1/test"]["post"]["security"] = None
        else:
            value["paths"]["/v1/test"]["post"]["requestBody"]["required"] = 1

    mutate_export(tree, change)
    assert guard.main(["--root", str(tree)]) == 1


def test_write_regenerates_export_only_and_is_idempotent(tree):
    mutate_export(tree, lambda value: value["paths"].clear())
    collection_before = (tree / guard.COLLECTION).read_bytes()
    assert guard.main(["--write", "--root", str(tree)]) == 0
    export_before = (tree / guard.EXPORT).read_bytes()
    assert guard.main(["--write", "--root", str(tree)]) == 0
    assert (tree / guard.EXPORT).read_bytes() == export_before
    assert (tree / guard.COLLECTION).read_bytes() == collection_before


@pytest.mark.parametrize(
    "method,endpoint",
    [("GET", "<<baseUrl>>/v1/test"), ("POST", "<<cfEdgeUrl>>/v1/test")],
)
def test_collection_requires_correct_method_and_origin(tree, method, endpoint):
    (tree / guard.COLLECTION).write_text(
        json.dumps({"requests": [{"method": method, "endpoint": endpoint}]})
    )
    assert guard.main(["--root", str(tree)]) == 1


@pytest.mark.parametrize(
    "bad", ["[", "null", '{"folders": [null]}', '{"requests": {}}']
)
def test_bad_collection_is_an_error_not_a_pass(tree, bad):
    (tree / guard.COLLECTION).write_text(bad)
    assert guard.main(["--root", str(tree)]) == 2


def test_missing_or_malformed_spec_fails_closed(tree):
    (tree / guard.SPEC).write_text("paths: [")
    assert guard.main(["--root", str(tree)]) == 2
    (tree / guard.SPEC).unlink()
    assert guard.main(["--root", str(tree)]) == 2


def test_extra_service_requests_are_preserved_and_allowed(tree):
    path = tree / guard.COLLECTION
    value = json.loads(path.read_text())
    extra = {"method": "GET", "endpoint": "<<mcpUrl>>/status"}
    value["requests"] = [copy.deepcopy(extra)]
    path.write_text(json.dumps(value))
    assert guard.check(tree) == []
    assert extra in json.loads(path.read_text())["requests"]


def test_new_curated_requests_match_auth_and_required_body_contract():
    spec = yaml.safe_load((guard.ROOT / guard.SPEC).read_text())
    rows = list(guard.requests(json.loads((guard.ROOT / guard.COLLECTION).read_text())))
    for path in ("/v1/embeddings", "/v1/moderations", "/v1/images/generations"):
        row = next(
            r
            for r in rows
            if r["endpoint"] == "<<baseUrl>>" + path and r["method"] == "POST"
        )
        headers = {h["key"]: h["value"] for h in row["headers"] if h["active"]}
        assert headers["X-SupremeAI-Key"] == "<<adminApiKey>>"
        assert headers["Content-Type"] == "application/json"
        assert row["auth"] == {"authType": "none", "authActive": True}
        schema_ref = spec["paths"][path]["post"]["requestBody"]["content"][
            "application/json"
        ]["schema"]["$ref"]
        schema = spec["components"]["schemas"][schema_ref.rsplit("/", 1)[1]]
        body = json.loads(row["body"]["body"])
        assert set(body) == set(schema["required"])
        assert all(isinstance(value, str) and value for value in body.values())


def test_public_gateway_get_examples_need_no_credentials():
    rows = list(guard.requests(json.loads((guard.ROOT / guard.COLLECTION).read_text())))
    for path in ("/v1/models", "/healthz"):
        row = next(
            r
            for r in rows
            if r["endpoint"] == "<<baseUrl>>" + path and r["method"] == "GET"
        )
        assert row["headers"] == []
        assert row["auth"] == {"authType": "none", "authActive": True}
        assert row["body"] == {"contentType": None, "body": ""}
