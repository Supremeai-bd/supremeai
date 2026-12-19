"""Learn → refine → reuse — audit fix pins (2026-12-09).

বাংলা: সিস্টেম কি শেখ (learn), শেখা জ্ঞান refine করতে পারে (refine), আর refine
করা জ্ঞান কি আবার ব্যবহার হয় (reuse) — তিনটাই যাচাই, সঙ্গে যেসব ভাঙা অংশ
ঠিক করা হয়েছে তার regression pin:

Capture (learn)
  * experience→signal promotion — find_similar hits ``meta.result``-এ nesting
    থাকে; পুরনো top-level read সবসময় 0 → block কখনো ফায়ার হত না।
  * onboarding /plan + /signal — ``LearningLoop.get_instance()`` /
    ``record_signal(kwargs)`` / ``suggest()`` / ``personalize_flow()`` — সব
    অস্তিত্বহীন API (ব্রড except-এ গিয়ে নিঃশব্দে মারা পড়ত)।
  * preferences upsert — একই ভুল API প্যাটার্ন।

Refine
  * seed_opportunities + standalone OP1/OP2/OP3 — wrong kwarg / wrong model
    fields → TypeError/ValidationError (lifespan "seed failed", 500s)।
  * advance_stage — invalid stage এখন LearningStageError (আগে গারবেজ write)।
  * pattern_miner — DecisionMetadata এর ফিল্ড ``decision``, ``decision_type``
    নয় → সব store decision "unknown" bucket-এ পড়ত।
  * admin_learning /run — decisions body-তে ছাড়া store থেকে নেয় (আগে
    production input-এর কোনো উৎস ছিল না)।

Reuse
  * chat ``_augment_prompt`` — #4054 templates কখনো live prompt-এ যেত না;
    এখন task-matched, capped, kill-switched block (shared builder
    ``render_learned_knowledge_block`` — deep research ও agent factory-ও
    এটিই ব্যবহার করে, 2026-12-09)।
  * ``ComposedContext.render`` — learned_skills accounting-এ ছিল কিন্তু
    render-এ যেত না (silent no-op)।
  * regression guard reader — ``inject_rule`` gate ছাড়া guard কখনো task
    filter-পাস করত না (writer ``block_rule`` লিখত)।
  * L2 — ``score``/``text`` key mismatch → sim=0.0 ও empty render।
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")
sys.path.insert(0, "core")


# ─────────────────────────────────────────────────────────────── fixtures ──


@pytest.fixture()
def tmp_loop_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Isolate the adaptive_engine LearningLoop store to a tmp SQLite file.

    learning_loop module-এর গ্লোবাল ``get_conn`` patch করা হয় — dual-import
    guard বলে দুই নামেও একটাই module object, তাই methods (record_signal,
    surface_opportunity, …) সব tmp store-এ লেখে।
    """
    from core.adaptive_engine import learning_loop as ll_mod

    db_file = tmp_path / "loop_store.db"

    def _conn() -> sqlite3.Connection:
        conn = sqlite3.connect(db_file)
        conn.row_factory = sqlite3.Row
        return conn

    mods = {ll_mod}
    for alias in ("adaptive_engine.learning_loop", "core.adaptive_engine.learning_loop"):
        mod = sys.modules.get(alias)
        if mod is not None:
            mods.add(mod)
    for mod in mods:
        monkeypatch.setattr(mod, "get_conn", _conn)

    loop = ll_mod.get_learning_loop()
    loop._ensure_schema()  # idempotent — tables now exist in the tmp file
    yield loop


# ──────────────────────────────────────────────────────────────── LEARN ───


def test_experience_promotion_fires_on_meta_nested_hits(
    tmp_loop_store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Promotion block must fire when hits nest ``result`` under ``meta``."""
    from core.adaptive_engine.experience_db import Experience, ExperienceDatabase

    db = ExperienceDatabase(db_path=str(tmp_path / "exp.db"))
    hits = [
        {
            "source": "chroma",
            "id": "a",
            "score": 0.95,
            "meta": {"result": "success"},
            "response": "",
            "text": "export pdf to json",
        },
        {
            "source": "chroma",
            "id": "b",
            "score": 0.92,
            "meta": {"result": "success"},
            "response": "",
            "text": "export pdf to json please",
        },
        {
            "source": "chroma",
            "id": "c",
            "score": 0.90,
            "meta": {"result": "failure"},
            "response": "",
            "text": "export pdf to json broken",
        },
    ]
    monkeypatch.setattr(db, "find_similar", lambda *a, **k: hits)

    exp_id = db.record_experience(
        Experience(request="export pdf to json", result="success", action_taken="structured output")
    )
    assert exp_id is not None

    signals = tmp_loop_store.list_signals(limit=50)
    repeated = [s for s in signals if s.kind == "REPEATED_SUCCESS"]
    assert repeated, "promotion must fire for ≥2 meta-nested success hits"
    assert isinstance(repeated[0].evidence, list)
    assert all(isinstance(e, dict) for e in repeated[0].evidence)
    assert repeated[0].capability_hint == "structured output"


def test_onboarding_signal_records_real_evolution_signal(tmp_loop_store) -> None:
    from core.api.routes.onboarding import OnboardingSignalRequest, record_onboarding_signal

    out = asyncio.run(
        record_onboarding_signal(
            OnboardingSignalRequest(user_id="u1", step_id="step-2", signal={"clicked": True})
        )
    )
    assert out == {"status": "recorded", "reorder": []}
    signals = tmp_loop_store.list_signals(limit=50)
    assert any(s.kind == "onboarding_interaction" for s in signals)


def test_onboarding_plan_records_intent_and_stays_honest(tmp_loop_store) -> None:
    from core.api.routes.onboarding import OnboardingPlanRequest, build_onboarding_plan

    out = asyncio.run(
        build_onboarding_plan(OnboardingPlanRequest(declared_goal="learn the product"))
    )
    # No personalization backend exists — honest fallback, never fabricated steps.
    assert out["status"] == "fallback"
    assert len(out["steps"]) >= 2
    signals = tmp_loop_store.list_signals(limit=50)
    assert any(s.kind == "onboarding_intent" for s in signals)


def test_preferences_upsert_records_adaptive_signal(tmp_loop_store) -> None:
    from core.api.routes import preferences as pref_mod
    from core.api.routes.preferences import PreferenceUpdate, upsert_preferences

    async def _noop_publish(*_a, **_k) -> None:
        return None

    async def _fake_extract(_payload):
        return {"source": "test"}

    with (
        patch.object(pref_mod, "db", SimpleNamespace(client=None)),
        patch.object(
            pref_mod, "theme_pubsub", SimpleNamespace(publish=_noop_publish)
        ),
        patch(
            "adaptive_engine.intent_parser.IntentParser.extract_context",
            new=_fake_extract,
        ),
    ):
        out = asyncio.run(
            upsert_preferences(
                PreferenceUpdate(theme="dark"), user={"sub": "u1"}, user_id=None
            )
        )

    assert out["status"] == "success"
    signals = tmp_loop_store.list_signals(limit=50)
    matched = [s for s in signals if s.kind == "preference_change"]
    assert matched, "preference change must persist a LearningLoop signal"
    assert matched[0].evidence[0]["modified_fields"] == ["theme"]


# ────────────────────────────────────────────────────────────── REFINE ────


def test_seed_opportunities_no_typeerror_and_idempotent(tmp_loop_store) -> None:
    from ecosystem.seed_ecosystem import seed_opportunities

    # Pre-fix: TypeError (include_archived kwarg) propagated OUT of the fn.
    created, skipped = seed_opportunities()
    assert (created, skipped) == (1, 0)
    created2, skipped2 = seed_opportunities()
    assert (created2, skipped2) == (0, 1)


def test_standalone_opportunity_endpoints_work(tmp_loop_store) -> None:
    """OP1/OP2/OP3 — pre-fix all three raised (500/409), now they succeed."""
    from ecosystem import standalone_app as sa

    # OP1 — list (pre-fix: TypeError on include_archived kwarg)
    opps = sa.admin_list_opportunities(include_archived=False, limit=10)
    assert isinstance(opps, list)

    # OP2 — create (pre-fix: ValidationError, wrong request fields)
    created = sa.admin_surface_opportunity(
        sa.OpportunityCreateRequest(requirement="Export PDF to JSON")
    )
    assert created is not None and created["opportunity_id"]

    # OP3 — advance with proposal link (pre-fix: TypeError on proposal_id kwarg)
    advanced = sa.admin_advance_opportunity(
        created["opportunity_id"],
        sa.OpportunityAdvanceRequest(to_stage="RESEARCH", proposal_id="prop-1"),
    )
    assert advanced["stage"] == "RESEARCH"
    assert advanced["proposal_id"] == "prop-1"

    # Invalid stage → honest 400 (never a silent garbage write)
    with pytest.raises(Exception) as excinfo:
        sa.admin_advance_opportunity(
            created["opportunity_id"],
            sa.OpportunityAdvanceRequest(to_stage="NOT_A_STAGE"),
        )
    assert getattr(excinfo.value, "status_code", None) == 400

    # include_archived=False really hides ARCHIVED rows
    sa.admin_advance_opportunity(
        created["opportunity_id"],
        sa.OpportunityAdvanceRequest(to_stage="ARCHIVED"),
    )
    visible = sa.admin_list_opportunities(include_archived=False, limit=10)
    assert created["opportunity_id"] not in {o["opportunity_id"] for o in visible}
    visible_all = sa.admin_list_opportunities(include_archived=True, limit=10)
    assert created["opportunity_id"] in {o["opportunity_id"] for o in visible_all}


def test_advance_stage_rejects_invalid_stage(tmp_loop_store) -> None:
    from core.adaptive_engine.learning_loop import LearningStageError

    with pytest.raises(LearningStageError):
        tmp_loop_store.advance_stage("opp-none", "TOTALLY_INVALID_STAGE")


def test_pattern_miner_buckets_on_decision_field() -> None:
    """DecisionMetadata has `decision`, not `decision_type` — must not bucket 'unknown'."""
    from core.learning.pattern_miner import mine_patterns

    decisions = [
        {
            "id": f"d{i}",
            "task_type": "chat",
            "decision": "use structured output",
            "outcome": "success",
            "evidence": ["evidence line"],
        }
        for i in range(3)
    ]
    patterns = mine_patterns(decisions, min_occurrences=3)
    assert len(patterns) == 1
    assert patterns[0].decision_type == "use structured output"


def test_run_learning_loop_end_to_end(tmp_path: Path) -> None:
    from core.learning.learning_loop import run_learning_loop

    decisions = [
        {
            "id": f"s{i}",
            "task_type": "chat",
            "decision": "verify before claiming",
            "outcome": "success",
            "evidence": ["checked the effect"],
        }
        for i in range(3)
    ] + [
        {
            "id": f"f{i}",
            "task_type": "chat",
            "decision": "skip the tests",
            "outcome": "failure",
            "evidence": ["shipped broken"],
        }
        for i in range(3)
    ]
    result = run_learning_loop(
        decisions=decisions,
        min_occurrences=3,
        skills_dir=str(tmp_path / "skills"),
        guards_dir=str(tmp_path / "guards"),
    )
    skills = list((tmp_path / "skills").glob("*.yaml"))
    guards = list((tmp_path / "guards").glob("*.yaml"))
    assert skills and guards, f"expected skill + guard files, got {result.to_dict()}"
    skill_text = skills[0].read_text(encoding="utf-8")
    assert "verify before claiming" in skill_text
    assert 'inject_rule: "on_task_assignment_if_similar"' in guards[0].read_text(
        encoding="utf-8"
    )


def test_admin_learning_run_falls_back_to_decision_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empty decisions body → mine from the decision store (refine input link)."""
    from core.api.routes import admin_learning as al

    captured: dict = {}

    async def _fake_query(**_kw):
        return [
            {
                "id": "1",
                "task_type": "chat",
                "decision": "from store",
                "outcome": "success",
            }
        ]

    def _fake_run(decisions, min_occurrences=3, skills_dir="", guards_dir=""):
        captured["decisions"] = decisions

        class _R:
            @staticmethod
            def to_dict():
                return {"patterns": 0}

        return _R()

    monkeypatch.setattr(al, "query_decisions", _fake_query)
    monkeypatch.setattr(al, "run_learning_loop", _fake_run)

    out = asyncio.run(al.run_learning_loop_endpoint(al.LearningLoopRequest(decisions=[])))
    assert out["status"] == "ok"
    assert out["decisions_used"] == 1
    assert captured["decisions"][0]["decision"] == "from store"


# ─────────────────────────────────────────────────────────────── REUSE ────


def test_augment_prompt_injects_learned_knowledge_block() -> None:
    """chat wiring — _augment_prompt must append the shared learned block."""
    import importlib

    chat = importlib.import_module("api.routes.chat")
    with (
        patch("api.routes.chat.recall_insights", return_value=[]),
        patch.object(
            chat,
            "render_learned_knowledge_block",
            return_value="LEARNED SKILLS — demo skill",
        ),
    ):
        out = asyncio.run(chat._augment_prompt("hello"))
    assert "HONESTY LESSONS" in out
    assert "LEARNED SKILLS — demo skill" in out


def test_augment_prompt_skips_learned_when_builder_empty() -> None:
    """Fail-honest: empty builder output → no learned section, no crash."""
    import importlib

    chat = importlib.import_module("api.routes.chat")
    with (
        patch("api.routes.chat.recall_insights", return_value=[]),
        patch.object(chat, "render_learned_knowledge_block", return_value=""),
    ):
        out = asyncio.run(chat._augment_prompt("hello"))
    assert "HONESTY LESSONS" in out
    assert "LEARNED SKILLS" not in out


def _write_chat_templates(tmp_path: Path) -> None:
    from core.learning.pattern_miner import DecisionPattern
    from core.learning.skill_template_writer import (
        write_regression_guard,
        write_skill_template,
    )

    write_skill_template(
        DecisionPattern(
            task_type="chat",
            decision_type="use_structured_output",
            outcome="success",
            count=5,
            confidence=0.8333,
            common_evidence=["verified effect before claiming success"],
            sample_decision_ids=["d1"],
        ),
        output_dir=tmp_path / "knowledge" / "skills",
    )
    write_regression_guard(
        DecisionPattern(
            task_type="chat",
            decision_type="skip_tests",
            outcome="failure",
            count=3,
            confidence=0.6,
            common_evidence=["shipped broken"],
        ),
        output_dir=tmp_path / "knowledge" / "regression_guards",
    )


def test_render_learned_knowledge_block_reads_and_filters(tmp_path: Path) -> None:
    """Shared builder: reads skills+guards, task filter, malformed file skipped."""
    from core.learning.skill_template_writer import render_learned_knowledge_block

    _write_chat_templates(tmp_path)
    # malformed YAML next to real templates must be skipped, never crash
    (tmp_path / "knowledge" / "skills" / "bad.yaml").write_text(
        "{{{ not yaml", encoding="utf-8"
    )

    block = render_learned_knowledge_block("chat", repo_root=tmp_path)
    assert "LEARNED SKILLS" in block
    assert "skill_chat_use_structured_output" in block
    assert "verified effect before claiming success" in block
    assert "guard_chat_skip_tests" in block
    assert "AVOID" in block

    # non-matching task → honest empty
    assert render_learned_knowledge_block("code_review", repo_root=tmp_path) == ""


def test_render_learned_knowledge_block_kill_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.learning.skill_template_writer import render_learned_knowledge_block

    _write_chat_templates(tmp_path)
    monkeypatch.setenv("SUPREMEAI_LEARNED_KNOWLEDGE", "0")
    assert render_learned_knowledge_block("chat", repo_root=tmp_path) == ""
    monkeypatch.setenv("SUPREMEAI_LEARNED_KNOWLEDGE", "off")
    assert render_learned_knowledge_block("chat", repo_root=tmp_path) == ""


def test_render_learned_knowledge_block_respects_cap(tmp_path: Path) -> None:
    from core.learning.skill_template_writer import render_learned_knowledge_block

    _write_chat_templates(tmp_path)
    block = render_learned_knowledge_block("chat", repo_root=tmp_path, max_chars=64)
    assert 0 < len(block) <= 64


def test_research_knowledge_block_carries_learned_and_insights() -> None:
    """deep research — _knowledge_block = promoted insights + learned block."""
    import importlib

    mod = importlib.import_module("api.routes.deep_research")

    async def _fake_recall(_q: str, *, limit: int = 3):
        return [
            {
                "candidate_id": 7,
                "task_family": "research",
                "approach": "verify sources",
                "steps": ["check"],
                "stop_conditions": [],
                "alternatives_rejected": [],
                "promoted_by": "ai-tier1-validator",
            }
        ]

    with (
        patch.object(mod, "recall_insights", _fake_recall),
        patch.object(
            mod,
            "render_learned_knowledge_block",
            return_value="LEARNED SKILLS — research pattern",
        ),
    ):
        out = asyncio.run(mod._knowledge_block("how do lenses work"))
    assert "SYSTEM KNOWLEDGE" in out
    assert "LEARNED SKILLS — research pattern" in out


def test_agent_factory_system_prompt_carries_learned_block() -> None:
    """agent factory — synthesized-agent prompt must include learned block."""
    import json as _json

    from core.agent_factory import DynamicAgentFactory

    captured: dict = {}

    async def _fake_acompletion(**kwargs):
        captured.update(kwargs)
        return {
            "text": _json.dumps(
                {"agent_name": "A", "description": "d", "script": "print(1)"}
            )
        }

    async def _noop(*_a, **_k) -> None:
        return None

    factory = DynamicAgentFactory()
    with (
        patch.object(factory, "_save_agent_to_registry", _noop),
        patch(
            "core.learning.skill_template_writer.render_learned_knowledge_block",
            return_value="LEARNED SKILLS — factory pattern",
        ),
    ):
        from core import agent_factory as af

        with patch.object(af.llm_gateway, "acompletion", _fake_acompletion):
            asyncio.run(factory.create_specialized_agent("build a scraper"))

    assert "LEARNED SKILLS — factory pattern" in captured.get("system_prompt", "")


def test_composed_context_renders_learned_skills(tmp_path: Path) -> None:
    from core.learning.pattern_miner import DecisionPattern
    from core.learning.skill_template_writer import write_skill_template
    from core.memory.context_tiers import compose_agent_context

    pattern = DecisionPattern(
        task_type="chat",
        decision_type="use_structured_output",
        outcome="success",
        count=5,
        confidence=0.8333,
        common_evidence=["verified effect before claiming success"],
        sample_decision_ids=["d1"],
    )
    write_skill_template(pattern, output_dir=tmp_path / "knowledge" / "skills")

    composed = asyncio.run(
        compose_agent_context(
            {"task_type": "chat", "task_id": "t1"},
            repo_root=tmp_path,
            total_budget=4096,
        )
    )
    assert composed.learned_skills, "compose must READ the written template"
    rendered = composed.render()
    assert "[Learned — skill templates" in rendered
    assert "skill_chat_use_structured_output" in rendered
    assert "verified effect before claiming success" in rendered


def test_regression_guard_readable_under_task_filter(tmp_path: Path) -> None:
    from core.learning.pattern_miner import DecisionPattern
    from core.learning.skill_template_writer import (
        read_regression_guards,
        write_regression_guard,
    )

    pattern = DecisionPattern(
        task_type="chat",
        decision_type="skip_tests",
        outcome="failure",
        count=4,
        confidence=0.6667,
        common_evidence=["shipped without tests"],
    )
    write_regression_guard(pattern, output_dir=tmp_path / "knowledge" / "regression_guards")

    got = read_regression_guards("chat", repo_root=tmp_path)
    assert [g["guard_id"] for g in got] == ["guard_chat_skip_tests"]

    # Legacy guard (writer before inject_rule existed) must also be injectable.
    legacy = tmp_path / "knowledge" / "regression_guards" / "guard_legacy.yaml"
    legacy.write_text(
        'guard_id: "guard_legacy"\ntask_type: "chat"\n'
        'failure_count: 2\nblock_rule: "warn_on_match"\n',
        encoding="utf-8",
    )
    ids = {g.get("guard_id") for g in read_regression_guards("chat", repo_root=tmp_path)}
    assert "guard_legacy" in ids

    # Non-matching task still filters everything out.
    assert read_regression_guards("code_review", repo_root=tmp_path) == []


def test_l2_retrieve_normalizes_score_and_text() -> None:
    from core.memory.context_tiers import L2Context

    class _FakeExpDB:
        def find_similar(self, *_a, **_k):
            return [
                {
                    "source": "chroma",
                    "id": "x",
                    "score": 0.91,
                    "meta": {"result": "success"},
                    "response": "",
                    "text": "use structured output",
                }
            ]

    class _FakeMemRepo:
        async def search_similar(self, *_a, **_k):
            return []

    l2 = asyncio.run(
        L2Context.retrieve(
            "how should I answer",
            tenant_id="tenant-1",
            experience_db=_FakeExpDB(),
            memory_repo=_FakeMemRepo(),
        )
    )
    assert l2.entries, "experience hit must survive retrieval"
    assert l2.entries[0]["similarity"] == pytest.approx(0.91)
    rendered = l2.render()
    assert "use structured output" in rendered
