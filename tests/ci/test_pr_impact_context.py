"""Tests for ops/ci/pr_impact_context.py (deterministic PR blast radius)."""

from ops.ci import pr_impact_context as ic

REGISTRY = {
    "services": {
        "api_blue": {"watch_paths": ["apps/gateway/**"], "exclude_paths": ["apps/gateway/tests/**"]},
        "brain": {"watch_paths": ["apps/core/services/brain/**"]},
        "old": {"watch_paths": ["apps/**"], "status": "retired"},
    }
}
MANIFEST = {"two_way": {"dirs": ["src"], "files": ["server.ts"]}, "unsynced": {"dirs": ["ops/ci"]}}


def test_affected_services_respects_watch_exclude_and_retired():
    paths = ["apps/gateway/main.py", "apps/gateway/tests/test_x.py"]
    assert ic.affected_services(paths, REGISTRY) == ["api_blue"]
    assert ic.affected_services(["apps/gateway/tests/test_x.py"], REGISTRY) == []


def test_synced_paths_classifies_zones_and_mirror():
    got = ic.synced_paths(["src/App.tsx", "server.ts", "ops/ci/x.py", "public-mirror/src/a.ts"], MANIFEST)
    assert got["two_way"] == ["src/App.tsx", "server.ts"]
    assert got["unsynced"] == ["ops/ci/x.py"]
    assert got["public_mirror"] == ["public-mirror/src/a.ts"]


def test_budgeted_files_parses_budget_table():
    src = 'BUDGETS = {\n  "apps/gateway/service/chat_completion/core.py": 1129,\n}'
    assert ic.budgeted_files(["apps/gateway/service/chat_completion/core.py", "x.py"], src) == {
        "apps/gateway/service/chat_completion/core.py": 1129}


def test_missing_sibling_flags_corpus_without_rebuild():
    notes = ic.missing_siblings(["infra/tiny-brain-distill/banglish_intent_knowledge.json"])
    assert any("traces_seed.jsonl" in n for n in notes)
    ok = ic.missing_siblings(["infra/tiny-brain-distill/banglish_intent_knowledge.json",
                              "infra/tiny-brain-distill/traces_seed.jsonl"])
    assert ok == []


def test_render_impact_empty_and_populated():
    assert "no service" in ic.render_impact({})
    assert "render_services_redeployed" in ic.render_impact({"render_services_redeployed": ["api_blue"]})


def test_build_impact_on_live_repo_config_is_failopen_and_real():
    impact = ic.build_impact([{"filename": "apps/gateway/main.py"}])
    assert isinstance(impact, dict)
    assert "api_blue" in impact.get("render_services_redeployed", [])
