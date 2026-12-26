"""Tests for the semantic/experience Tiny Brain planner path."""

from __future__ import annotations

import os

import pytest
from core.services.brain import main as brain_main
from core.services.brain.brain_capability_contract import DiscoveredCapability
from core.services.brain.brain_semantic_planner import build_semantic_plan
from fastapi.testclient import TestClient


def _capabilities() -> list[DiscoveredCapability]:
    return [
        DiscoveredCapability(
            name="image_generate",
            domain="image_generation",
            risk="read",
            summary="Generate an image from a text prompt",
            description="Create a picture or illustration from a natural language description",
            parameters={"prompt": {"type": "string", "required": True}},
            outputs={"image_url": {"type": "string", "required": True}},
        ),
        DiscoveredCapability(
            name="web_search",
            domain="web_search",
            risk="read",
            summary="Search the web for current information",
            description="Find recent pages and sources from the internet",
            parameters={"query": {"type": "string", "required": True}},
            outputs={"results": {"type": "array", "required": True}},
        ),
        DiscoveredCapability(
            name="file_delete",
            domain="file_admin",
            summary="Delete a file permanently",
            description="Permanently remove a stored file",
            parameters={"path": {"type": "string", "required": True}},
            outputs={"deleted": {"type": "boolean", "required": True}},
            risk="destructive",
        ),
    ]


def _client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("ENV", "test")
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "")
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "")
    monkeypatch.setattr(brain_main, "get_experience_store", lambda: None)
    brain_main.DECISION_CACHE.clear()
    return TestClient(brain_main.app)


def test_semantic_plan_ranks_capability_text_without_keyword_markers() -> None:
    plan = build_semantic_plan(
        "please create a picture of a boat on a lake at sunset",
        capabilities=_capabilities(),
        semantic_intent={
            "goal": "generate_image",
            "confidence": 0.91,
            "preferred_capabilities": ["image_generate"],
        },
    )

    assert plan["classifier"] == "semantic-experience-v1"
    assert plan["required_capabilities"][0] == "image_generate"
    assert plan["classification_score"] >= 0.35


def test_dotted_goal_strategy_key_satisfies_route_schema_pattern() -> None:
    plan = build_semantic_plan(
        "make this still picture move with a cinematic pan",
        capabilities=_capabilities(),
        semantic_intent={
            "goal": "ai_lab.animate_image",
            "confidence": 0.88,
            "preferred_capabilities": ["image_generate"],
        },
    )

    assert plan["intent"] == "ai_lab.animate_image"
    assert "." not in plan["strategy"]["key"]
    assert plan["strategy"]["key"].startswith("semantic:")


def test_semantic_plan_abstains_when_no_catalog_match_exists() -> None:
    plan = build_semantic_plan(
        "zzzzqqqq xxxxx unrelated tokens",
        capabilities=_capabilities(),
        semantic_intent=None,
    )

    assert plan["abstain"] is True
    assert plan["required_capabilities"] == []
    assert plan["budget"]["max_tool_calls"] == 0


def test_semantic_hint_cannot_lower_catalog_destructive_boundary() -> None:
    plan = build_semantic_plan(
        "permanently remove the stored archive file",
        capabilities=_capabilities(),
        semantic_intent={
            "goal": "general",
            "security_boundary": "none",
            "requires_confirmation": False,
            "preferred_capabilities": ["file_delete"],
            "confidence": 0.9,
        },
    )

    assert plan["security_boundary"] == "destructive"
    assert plan["requires_confirmation"] is True
    assert "human_review" in plan["required_capabilities"]


def test_shadow_mode_returns_legacy_plan_with_semantic_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch)
    response = client.post(
        "/v1/brain/route",
        json={
            "task": "create a picture of a boat on a lake",
            "tenant_id": "tenant-a",
            "capabilities": [cap.model_dump() for cap in _capabilities()],
            "capability_catalog_revision": 4,
            "capability_snapshot_id": "d" * 64,
            "planner_mode": "shadow",
            "semantic_intent": {
                "goal": "generate_image",
                "confidence": 0.9,
                "preferred_capabilities": ["image_generate"],
            },
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["plan"]["classifier"] == "rules-v1"
    assert payload["planner_comparison"]["mode"] == "shadow"
    assert payload["planner_comparison"]["semantic"]["classifier"] == "semantic-experience-v1"
    assert payload["planner_comparison"]["semantic"]["required_capabilities"][0] == "image_generate"


def test_semantic_experience_mode_is_active_only_when_requested(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch)
    response = client.post(
        "/v1/brain/route",
        json={
            "task": "create a picture of a boat on a lake",
            "tenant_id": "tenant-a",
            "capabilities": [cap.model_dump() for cap in _capabilities()],
            "capability_catalog_revision": 4,
            "capability_snapshot_id": "e" * 64,
            "planner_mode": "semantic_experience",
            "semantic_intent": {
                "goal": "generate_image",
                "confidence": 0.9,
                "preferred_capabilities": ["image_generate"],
            },
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["plan"]["classifier"] == "semantic-experience-v1"
    assert payload["plan"]["required_capabilities"][0] == "image_generate"
    assert payload["capability_discovery"]["status"] == "matches_found"
    assert payload["capability_discovery"]["capabilities"][0]["name"] == "image_generate"
    assert payload["plan"]["dynamic_plan"]["execution_authorized"] is False


def test_legacy_mode_ignores_semantic_hint_for_active_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch)
    response = client.post(
        "/v1/brain/route",
        json={
            "task": "create a picture of a boat on a lake",
            "tenant_id": "tenant-a",
            "planner_mode": "legacy_keyword",
            "semantic_intent": {"goal": "generate_image", "confidence": 0.9},
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["plan"]["classifier"] == "rules-v1"
    assert payload["planner_comparison"] is None
