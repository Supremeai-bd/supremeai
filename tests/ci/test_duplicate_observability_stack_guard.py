"""Regression tests for the duplicate-observability-stack guard (Issue #2369).

#2369 acceptance calls for "no duplicate observability stack". The repo's
OpenTelemetry initialization must live in exactly one canonical module
(``core/observability/telemetry.py``); a second module that defines its own
``init_telemetry``/``setup_tracing`` or instantiates ``TracerProvider`` /
calls ``set_tracer_provider`` is a shadow (split-brain) observability stack.

Loads ``ops/ci/duplicate_observability_stack_guard.py`` via importlib only
(stdlib ``ast``; never imports ``core.agents``), so the suite stays hermetic and
sandbox-runnable.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
GUARD = ROOT / "ops" / "ci" / "duplicate_observability_stack_guard.py"


def _load():
    spec = importlib.util.spec_from_file_location("dup_obs_stack_ut", GUARD)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("dup_obs_stack_ut", mod)
    spec.loader.exec_module(mod)
    return mod


_mod = _load()
find_duplicate_observability_stacks = _mod.find_duplicate_observability_stacks


def test_real_repo_has_no_duplicate_observability_stack():
    # The shipped repo must already satisfy the invariant, otherwise wiring this
    # guard into run_all_guards would break CI on the real tree.
    assert find_duplicate_observability_stacks(_mod.REPO_ROOT) == []


def _fake_repo(tree: dict[str, str]) -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="dup-obs-"))
    for rel, content in tree.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return root


def test_second_stack_is_detected():
    root = _fake_repo({
        "apps/core/observability/telemetry.py": (
            "import trace\n"
            "def init_telemetry():\n"
            "    p = TracerProvider()\n"
            "    trace.set_tracer_provider(p)\n"
        ),
        "apps/core/telemetry/__init__.py": (
            "from core.observability.telemetry import get_tracer\n"
        ),
        "core/services/shadow.py": (
            "import trace\n"
            "def init_telemetry():\n"
            "    p = TracerProvider()\n"
            "    trace.set_tracer_provider(p)\n"
        ),
    })
    problems = find_duplicate_observability_stacks(root)
    text = "\n".join(problems)
    assert problems, "second observability stack must be detected"
    assert "core/services/shadow.py" in text
    assert "defines forbidden telemetry primitive 'init_telemetry'" in text
    assert "instantiates provider 'TracerProvider'" in text
    assert "calls 'set_tracer_provider'" in text
    # The canonical module and the sanctioned shim must NOT be flagged.
    assert "apps/core/observability/telemetry.py" not in text
    assert "apps/core/telemetry/__init__.py" not in text


def test_clean_consumer_and_shim_are_not_flagged():
    root = _fake_repo({
        "apps/core/observability/telemetry.py": (
            "import trace\n"
            "def init_telemetry():\n"
            "    trace.set_tracer_provider(TracerProvider())\n"
        ),
        "apps/core/telemetry/__init__.py": "from core.observability.telemetry import get_tracer\n",
        "core/services/worker.py": (
            "from core.observability.telemetry import get_tracer\n"
            "def handle():\n"
            "    return get_tracer()\n"  # usage, not a re-definition -> fine
        ),
    })
    assert find_duplicate_observability_stacks(root) == []


def test_docstring_and_comment_mentions_are_not_flagged():
    # ast-based scan must ignore prose (docstrings/comments) that merely mention
    # the forbidden primitives.
    root = _fake_repo({
        "apps/core/observability/telemetry.py": "def init_telemetry():\n    pass\n",
        "core/services/notes.py": (
            '"""Example: def init_telemetry(): TracerProvider() here."""\n'
            "# call init_telemetry() and set_tracer_provider() in the docs only\n"
            "def explain():\n"
            "    return 'def init_telemetry() example'\n"
        ),
    })
    assert find_duplicate_observability_stacks(root) == []


def test_core_tests_are_excluded():
    root = _fake_repo({
        "apps/core/observability/telemetry.py": "def init_telemetry():\n    pass\n",
        "core/tests/test_tele.py": (
            "def init_telemetry():\n"
            "    TracerProvider()\n"
            "    set_tracer_provider(None)\n"
        ),
    })
    # A second stack inside core/tests must be ignored (test doubles live there).
    assert find_duplicate_observability_stacks(root) == []
