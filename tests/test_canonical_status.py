"""Regression battery for core/contracts/canonical_status.py (Issues #1096, #1097).

Locks the two defect classes the root audit found:

  HealthStatus — 5 definitions, 4 vocabularies. `system_deep_health` reported
                 supabase `healthy` on an HTTP 404 while `health_dashboard`
                 reported `unknown` on 401, because they read different value
                 sets. (#1032 is the symptom.)

  TaskType     — 6 definitions across 3 domains. `intent.py` emits `"coding"`
                 while `intelligent_cache_bridge` looks up `"CODE"`; they never
                 match, so the semantic cache never hits and the system never
                 learns. (#1037 is the symptom.)

The consolidation policy these tests enforce is the one already documented in
`core/intent_router.py`: "delete না করে merge/facade রাখা" — merge into the best
implementation, keep a facade, never delete functionality. A prior
consolidation deleted a sync algorithm without a facade and broke its tests.
So: every legacy spelling must still resolve, and nothing may be dropped.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.contracts.canonical_status import (  # noqa: E402
    CiTaskType,
    HealthStatus,
    QueuedTaskType,
    TaskType,
    UnknownHealthStatus,
    UnknownTaskType,
    is_healthy,
    normalize_health_status,
    normalize_task_type,
)


# ── HealthStatus: no legacy spelling may become unrepresentable ─────────────

@pytest.mark.tier1
@pytest.mark.parametrize("legacy,expected", [
    # health_routes.py
    ("healthy", HealthStatus.HEALTHY),
    ("degraded", HealthStatus.DEGRADED),
    ("unhealthy", HealthStatus.UNHEALTHY),
    # health_check.py
    ("unknown", HealthStatus.UNKNOWN),
    # adaptive_engine/health_model.py — UPPERCASE
    ("HEALTHY", HealthStatus.HEALTHY),
    ("DEGRADED", HealthStatus.DEGRADED),
    ("WARNING", HealthStatus.DEGRADED),
    ("CRITICAL", HealthStatus.UNHEALTHY),
    ("MAINTENANCE", HealthStatus.MAINTENANCE),
    # worker_service.py — worker-lifecycle words
    ("ready", HealthStatus.HEALTHY),
    ("not_ready", HealthStatus.UNHEALTHY),
])
def test_every_legacy_health_spelling_still_resolves(legacy, expected):
    """The union must cover all five prior definitions — nothing dropped."""
    assert normalize_health_status(legacy) is expected


@pytest.mark.tier1
def test_health_status_is_case_insensitive():
    assert normalize_health_status("Healthy") is HealthStatus.HEALTHY
    assert normalize_health_status("  READY  ") is HealthStatus.HEALTHY


@pytest.mark.tier1
def test_unknown_health_status_raises_instead_of_being_coerced():
    """Coercing an unclassifiable status to `unknown` is how a false-green
    survives. The system must surface it instead."""
    with pytest.raises(UnknownHealthStatus):
        normalize_health_status("definitely-not-a-status")


@pytest.mark.tier1
def test_is_healthy_is_fail_closed():
    assert is_healthy("healthy") is True
    assert is_healthy("HEALTHY") is True
    assert is_healthy("ready") is True
    # Everything else — including garbage — is NOT healthy.
    for v in ("degraded", "unhealthy", "unknown", "maintenance", "garbage", None):
        assert is_healthy(v) is False, v


@pytest.mark.tier1
def test_health_status_enum_is_lowercase_on_the_wire():
    """External consumers (UptimeRobot, Render probes) expect lowercase."""
    for member in HealthStatus:
        assert member.value == member.value.lower(), member


# ── TaskType: the cache loop must be closable ───────────────────────────────

@pytest.mark.tier1
@pytest.mark.parametrize("legacy,expected", [
    # intent.py
    ("general", TaskType.GENERAL),
    ("coding", TaskType.CODING),
    ("translation", TaskType.TRANSLATION),
    ("sentiment", TaskType.SENTIMENT),
    ("vision", TaskType.VISION),
    ("reasoning", TaskType.REASONING),
    ("admin", TaskType.ADMIN),
    # intelligent_cache_bridge.py — the vocabulary that never matched
    ("code", TaskType.CODING),
    ("CODE", TaskType.CODING),
    ("chat", TaskType.GENERAL),
    ("CHAT", TaskType.GENERAL),
    ("bengali", TaskType.TRANSLATION),
    ("summarize", TaskType.SUMMARIZATION),
    ("translate", TaskType.TRANSLATION),
    ("classify", TaskType.CLASSIFICATION),
    ("debug", TaskType.DEBUGGING),
    ("refactor", TaskType.CODING),
    # dynamic_ai/orchestrator.py
    ("code_generation", TaskType.CODING),
    ("code_review", TaskType.REVIEW),
    ("creative_writing", TaskType.CREATIVE),
    ("summarization", TaskType.SUMMARIZATION),
    # multi_account_rotator.py
    ("debugging", TaskType.DEBUGGING),
])
def test_every_legacy_task_type_still_resolves(legacy, expected):
    assert normalize_task_type(legacy) is expected


@pytest.mark.tier1
def test_the_cache_loop_now_closes():
    """THE headline fix for #1037.

    `intent.py` classifies as "coding"; `intelligent_cache_bridge` looked up
    "CODE". Both normalise to the same canonical value, so the cache key
    matches and the semantic cache can finally hit.
    """
    emitted_by_intent = "coding"
    looked_up_by_cache = "CODE"
    assert normalize_task_type(emitted_by_intent) is normalize_task_type(looked_up_by_cache)


@pytest.mark.tier1
def test_every_cache_bridge_vocabulary_word_maps_into_the_canonical_set():
    """No word from the bridge's set may fall outside the union."""
    bridge_words = ["code", "reasoning", "bengali", "chat", "summarize",
                    "translate", "classify", "debug", "refactor", "review"]
    for w in bridge_words:
        assert normalize_task_type(w) in set(TaskType), w


@pytest.mark.tier1
def test_unknown_task_type_raises():
    with pytest.raises(UnknownTaskType):
        normalize_task_type("not-a-real-task-type")


# ── The two genuinely-different domains are honestly renamed, not deleted ───

@pytest.mark.tier1
def test_queued_task_types_are_preserved_verbatim():
    """`CODE_PUSH`/`VPN_SWITCH` are queued worker jobs, not LLM intents. They
    keep every value — the collision was the name, not the data."""
    assert {t.value for t in QueuedTaskType} == {
        "CODE_PUSH", "NEW_SITE_VISIT", "SKILL_GENERATION",
        "VPN_SWITCH", "AUTO_EVOLUTION_PATCH", "HITL_SUSPENSION",
    }


@pytest.mark.tier1
def test_ci_task_types_are_preserved_verbatim():
    assert {t.value for t in CiTaskType} == {
        "audit", "fix", "review", "ci-fix",
        "security", "cleanup", "verification", "merge",
    }


@pytest.mark.tier1
def test_renamed_domains_no_longer_collide_with_task_type():
    """After the rename, `TaskType` no longer shares a name with a queue or CI
    vocabulary — which is what removes them from the duplicate-class count."""
    assert "CODE_PUSH" not in {t.value for t in TaskType}
    assert "ci-fix" not in {t.value for t in TaskType}


# ── Consolidation policy: merge, never regress ──────────────────────────────

@pytest.mark.tier1
def test_no_legacy_value_was_dropped_in_health_status():
    """Union guarantee: every value from all five prior definitions maps in."""
    prior_values = {
        "healthy", "degraded", "unhealthy", "unknown",              # 3 defs
        "HEALTHY", "DEGRADED", "WARNING", "CRITICAL", "MAINTENANCE",  # health_model
        "ready", "not_ready",                                        # worker_service
    }
    for v in prior_values:
        assert normalize_health_status(v) in set(HealthStatus), v


@pytest.mark.tier1
def test_no_legacy_value_was_dropped_in_task_type():
    prior_values = [
        "general", "coding", "translation", "sentiment", "vision", "reasoning", "admin",
        "code", "chat", "bengali", "summarize", "translate", "classify", "debug",
        "refactor", "review",
        "code_generation", "code_review", "creative_writing", "summarization",
        "debugging",
    ]
    for v in prior_values:
        assert normalize_task_type(v) in set(TaskType), v


@pytest.mark.tier1
def test_guard_exempts_a_name_only_while_its_canonical_module_exists():
    """The canonical-home exemption must re-arm if the module is deleted,
    otherwise it becomes a permanent hole in the duplicate check."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "dg", ROOT / "ops" / "ci" / "duplication_guard.py")
    dg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dg)  # type: ignore[union-attr]

    # present -> exempt
    assert dg._canonical_home_ok("HealthStatus", ["apps/core/contracts/canonical_status.py"], ROOT)
    # absent -> NOT exempt
    assert not dg._canonical_home_ok("NotAVocabulary", ["a.py"], ROOT)


# ════════════════════════════════════════════════════════════════════════════
# Facade migration (the second half of #1096/#1097)
#
# The canonical module is only useful once the duplicates actually USE it.
# These tests lock the migration: every legacy member name that the old
# modules referenced must still resolve, because the modules now re-export
# the canonical enum instead of declaring their own.
# ════════════════════════════════════════════════════════════════════════════

@pytest.mark.tier1
@pytest.mark.parametrize("member", [
    # core/intelligent_cache_bridge.py used these
    "CODE", "CHAT", "BENGALI", "SUMMARIZE", "TRANSLATE", "CLASSIFY", "DEBUG", "REFACTOR",
    # core/services/dynamic_ai/orchestrator.py used these
    "CODE_GENERATION", "CODE_REVIEW", "CREATIVE_WRITING", "GENERAL", "REASONING", "SUMMARIZATION",
    # core/tools/security_tools/multi_account_rotator.py used these
    "CODING", "DEBUGGING", "RESEARCH", "CREATIVE",
    # core/intent.py declared its members in lowercase
    "general", "coding", "reasoning", "translation", "summarization",
    "sentiment", "vision", "creative", "research", "review", "debugging",
    "classification", "admin",
])
def test_every_legacy_member_name_still_resolves(member):
    """The migrated modules re-export TaskType; their call sites must not break."""
    assert hasattr(TaskType, member), member


@pytest.mark.tier1
def test_legacy_members_are_aliases_not_new_values():
    """An alias must not create a new canonical value, or the vocabulary grows
    every time a module is migrated."""
    assert TaskType.CODE is TaskType.CODING
    assert TaskType.CHAT is TaskType.GENERAL
    assert TaskType.BENGALI is TaskType.TRANSLATION
    assert TaskType.SUMMARIZE is TaskType.SUMMARIZATION
    assert len(set(t.value for t in TaskType)) == len(list(TaskType))


@pytest.mark.tier1
def test_the_cache_key_now_matches_across_all_caller_vocabularies():
    """THE #1037 fix.

    `generate_cache_key()` embeds the task type. Before canonicalisation the
    four caller vocabularies produced four different keys for one request, so
    the cache never hit and the system never learned. Every spelling must now
    collapse to the same canonical string.
    """
    spellings = ["coding", "CODE", "code", "code_generation", "Code"]
    canonical = {normalize_task_type(s).value for s in spellings}
    assert canonical == {"coding"}, canonical


@pytest.mark.tier1
def test_compression_strategies_are_collision_free_and_keep_the_stricter_choice():
    """Canonicalising merged two dict keys into one, so one strategy had to win.

    BENGALI said "conservative" and TRANSLATE said "balanced"; both are now
    `translation`. The stricter value must win — Bengali script is fragile under
    lossy compression, and losing aggressive compression is recoverable while
    losing conservative compression is not.
    """
    import ast as _ast
    import pathlib as _pathlib

    src = (_pathlib.Path(__file__).resolve().parents[1]
           / "apps" / "core" / "cache" / "intelligent_cache_bridge.py").read_text(encoding="utf-8")
    tree = _ast.parse(src)
    mapping = None
    for node in _ast.walk(tree):
        if isinstance(node, _ast.Assign) and any(
                isinstance(t, _ast.Name) and t.id == "COMPRESSION_STRATEGIES"
                for t in node.targets):
            mapping = node.value
    assert mapping is not None, "COMPRESSION_STRATEGIES not found"

    keys = [getattr(TaskType, _ast.unparse(k).split(".")[-1]) for k in mapping.keys]
    assert len(keys) == len(set(keys)), "collision: two entries map to one canonical key"
    assert mapping.values[2].value == "conservative" or any(
        getattr(TaskType, _ast.unparse(k).split(".")[-1]) is TaskType.TRANSLATION
        and v.value == "conservative"
        for k, v in zip(mapping.keys, mapping.values)
    ), "translation lost its stricter (conservative) strategy"


@pytest.mark.tier1
def test_health_model_latent_bug_is_fixed():
    """`HealthStatus.DOWN` was referenced but never defined on the local enum,
    so the deployment-correlation branch raised AttributeError. The vocabulary
    audit surfaced it; it must stay fixed."""
    import pathlib as _pathlib

    src = (_pathlib.Path(__file__).resolve().parents[1]
           / "apps" / "core" / "adaptive_engine" / "health_model.py").read_text(encoding="utf-8")
    code_lines = [l for l in src.splitlines()
                  if not l.strip().startswith("#") and "HealthStatus.DOWN" in l]
    assert code_lines == [], f"HealthStatus.DOWN still referenced: {code_lines}"


@pytest.mark.tier1
def test_diagram_type_has_the_members_its_own_prompts_reference():
    """`VisionAnalyzer.analyze()` builds a dict literal keyed by
    `DiagramType.CLASS` and `DiagramType.SEQUENCE`, which did not exist — the
    whole analyzer raised AttributeError on every call."""
    import ast as _ast
    import pathlib as _pathlib

    src = (_pathlib.Path(__file__).resolve().parents[1]
           / "apps" / "core" / "services" / "diagram_parser_service.py").read_text(encoding="utf-8")
    tree = _ast.parse(src)
    members = set()
    for node in _ast.walk(tree):
        if isinstance(node, _ast.ClassDef) and node.name == "DiagramType":
            members = {s.targets[0].id for s in node.body
                       if isinstance(s, _ast.Assign) and isinstance(s.targets[0], _ast.Name)}
    for used in ("CLASS", "SEQUENCE", "IMAGE"):
        assert used in members, f"DiagramType.{used} referenced but not defined"


# ════════════════════════════════════════════════════════════════════════════
# health_model.py migration (the last divergent HealthStatus)
# ════════════════════════════════════════════════════════════════════════════

@pytest.mark.tier1
@pytest.mark.parametrize("member,expected", [
    ("WARNING", "degraded"),
    ("CRITICAL", "unhealthy"),
])
def test_health_model_legacy_members_are_aliases(member, expected):
    """`health_model.py` spelled these in UPPERCASE. They are aliases now, so
    the module re-exports the canonical enum with no call-site change."""
    got = getattr(HealthStatus, member)
    assert got.value == expected
    assert got is normalize_health_status(expected)


@pytest.mark.tier1
def test_health_aliases_do_not_grow_the_vocabulary():
    assert len(set(m.value for m in HealthStatus)) == 5
    assert len(list(HealthStatus)) == 5


@pytest.mark.tier1
def test_old_database_rows_still_load():
    """health_model wrote `str(member)` to the DB, so rows created before the
    migration hold "HEALTHY". The read path goes through the normaliser, which
    must accept both spellings or existing rows stop loading."""
    for legacy in ("HEALTHY", "DEGRADED", "WARNING", "CRITICAL", "UNKNOWN", "MAINTENANCE"):
        assert normalize_health_status(legacy) in set(HealthStatus), legacy
    # and the new spelling round-trips
    for member in HealthStatus:
        assert normalize_health_status(member.value) is member


@pytest.mark.tier1
def test_severity_ordering_kept_the_worse_level_on_collapse():
    """WARNING(3)+DEGRADED(4) collapsed to DEGRADED, CRITICAL(5) to UNHEALTHY.
    A monitoring scale must never under-report, so the worse severity wins."""
    import ast as _ast
    import pathlib as _pathlib

    src = (_pathlib.Path(__file__).resolve().parents[1]
           / "apps" / "core" / "adaptive_engine" / "health_model.py").read_text(encoding="utf-8")
    tree = _ast.parse(src)
    sev = None
    for node in _ast.walk(tree):
        if isinstance(node, _ast.Assign) and any(
                isinstance(t, _ast.Name) and t.id == "_SEVERITY" for t in node.targets):
            sev = {_ast.unparse(k).split(".")[-1]: v.value for k, v in zip(node.value.keys, node.value.values)}
    assert sev is not None, "_SEVERITY not found"
    assert sev["DEGRADED"] > sev["UNKNOWN"] > sev["HEALTHY"], sev
    assert sev["UNHEALTHY"] > sev["DEGRADED"], sev
    assert "WARNING" not in sev and "CRITICAL" not in sev, "legacy members still keyed"


# বাংলা মন্তব্য (#1102): gate-কে শুধু import নয়, বাস্তব RED/GREEN fixture দিয়ে যাচাই।
@pytest.fixture
def canonical_guard_tree(tmp_path):
    from ops.ci import duplication_guard

    home = tmp_path / "apps/core/contracts/canonical_status.py"
    home.parent.mkdir(parents=True)
    home.write_bytes((ROOT / "apps/core/contracts/canonical_status.py").read_bytes())
    return duplication_guard, tmp_path, home


def test_guard_accepts_facade_import_without_executing_source(canonical_guard_tree):
    guard, root, _ = canonical_guard_tree
    source = root / "apps/core/facade.py"
    source.write_text("from core.contracts.canonical_status import HealthStatus, TaskType\nraise RuntimeError('must not execute')\n")
    assert guard.check(root) == []


@pytest.mark.parametrize("declaration", [
    "class HealthStatus: pass\n",
    "if True:\n    class TaskType: pass\n",
    "def nested():\n    class HealthStatus: pass\n",
])
def test_guard_rejects_local_declarations_even_with_valid_canonical_home(canonical_guard_tree, declaration):
    guard, root, _ = canonical_guard_tree
    (root / "apps/core/regression.py").write_text(declaration)
    failures = guard.check(root)
    assert len(failures) == 1
    assert "core/regression.py:" in failures[0]
    assert "must be imported" in failures[0]


@pytest.mark.parametrize("replacement", [None, "# class HealthStatus(StrEnum): pass\n", "class HealthStatus: pass\n", "class :\n"])
def test_guard_missing_or_invalid_home_is_not_a_permanent_exemption(canonical_guard_tree, replacement):
    guard, root, home = canonical_guard_tree
    if replacement is None:
        home.unlink()
    else:
        home.write_text(replacement)
    assert not guard._canonical_home_ok("HealthStatus", [home.relative_to(root).as_posix()], root)
    assert any("missing or invalid canonical enum HealthStatus" in failure for failure in guard.check(root))


def test_guard_does_not_exempt_unknown_name_or_wrong_home(canonical_guard_tree):
    guard, root, _ = canonical_guard_tree
    assert not guard._canonical_home_ok("NotAVocabulary", ["core/facade.py"], root)
    assert not guard._canonical_home_ok("HealthStatus", ["core/facade.py"], root)


def test_guard_fails_closed_on_uninspectable_production_file(canonical_guard_tree):
    guard, root, _ = canonical_guard_tree
    (root / "apps/core/broken.py").write_text("class broken syntax\n")
    assert any("cannot inspect source" in failure for failure in guard.check(root))


def test_guard_excludes_test_fixture_classes_only(canonical_guard_tree):
    guard, root, _ = canonical_guard_tree
    tests = root / "apps/core/tests"
    tests.mkdir()
    (tests / "test_fake.py").write_text("class HealthStatus: pass\n")
    assert guard.check(root) == []
    (root / "apps/core/real.py").write_text("class HealthStatus: pass\n")
    assert len(guard.check(root)) == 1


def test_guard_cli_blocks_regression_and_is_in_fast_roster(canonical_guard_tree):
    import subprocess
    from ops.ci.run_all_guards import GUARDS, is_fast

    guard, root, _ = canonical_guard_tree
    script = ROOT / "ops/ci/duplication_guard.py"
    assert subprocess.run([sys.executable, str(script), "--check", "--root", str(root)], capture_output=True).returncode == 0
    (root / "apps/core/regression.py").write_text("class TaskType: pass\n")
    assert subprocess.run([sys.executable, str(script), "--check", "--root", str(root)], capture_output=True).returncode == 1
    entry = ["python", "ops/ci/duplication_guard.py", "--check"]
    assert entry in GUARDS
    assert is_fast(entry)


def test_guard_rejects_second_definition_inside_canonical_home(canonical_guard_tree):
    guard, root, home = canonical_guard_tree
    with home.open("a") as stream:
        stream.write("\nclass HealthStatus(StrEnum):\n    BROKEN = 'broken'\n")
    assert not guard._canonical_home_ok("HealthStatus", [home.relative_to(root).as_posix()], root)
    assert guard.check(root)
