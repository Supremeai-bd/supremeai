"""Smoke tests for ops/ci/shrink_closure_check.py resolution rules."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "shrink_closure_check", ROOT / "ops/ci/shrink_closure_check.py")
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)


def test_sibling_bare_import_resolves():
    known = {"ops/ci/a.py", "ops/ci/b.py"}
    assert M._resolve("ops/ci/a.py", "b", 0, known) == "ops/ci/b.py"


def test_lib_prefixed_import_resolves():
    known = {"ops/ci/a.py", "ops/lib/smart_common.py"}
    assert M._resolve("ops/ci/a.py", "lib.smart_common", 0, known) == \
        "ops/lib/smart_common.py"


def test_relative_import_resolves():
    known = {"ops/ci/a.py", "ops/ci/b.py"}
    assert M._resolve("ops/ci/a.py", "b", 1, known) == "ops/ci/b.py"
    assert M._resolve("ops/ci/a.py", "", 1, known) is None


def test_ops_subdir_bare_import_resolves():
    known = {"tests/test_x.py", "ops/tower/work_queue_query_reference.py"}
    assert M._resolve("tests/test_x.py", "work_queue_query_reference", 0,
                      known) == "ops/tower/work_queue_query_reference.py"
