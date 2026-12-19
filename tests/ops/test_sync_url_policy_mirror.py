"""Tests for the explicit, non-runtime browser mirror maintenance tool."""
# বাংলা মন্তব্য (#2297 DEC-2): `sync_url_policy_mirror.py`-এর drift, write, mode ও symlink যাচাই।
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/ops/sync_url_policy_mirror.py"
spec = importlib.util.spec_from_file_location("sync_url_policy_mirror", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


@pytest.fixture
def layout(tmp_path):
    (tmp_path / "core").mkdir()
    (tmp_path / "browser").mkdir()
    (tmp_path / "core/url_policy.py").write_bytes(b"canonical\n")
    (tmp_path / "browser/url_policy.py").write_bytes(b"old\n")
    return tmp_path


def test_check_detects_drift_without_writing(layout):
    assert module.sync(layout) == "drift"
    assert (layout / "browser/url_policy.py").read_bytes() == b"old\n"


def test_write_copies_exact_bytes_preserving_mode_and_is_idempotent(layout):
    dest = layout / "browser/url_policy.py"
    dest.chmod(0o640)
    assert module.sync(layout, write=True) == "updated"
    assert dest.read_bytes() == b"canonical\n"
    assert dest.stat().st_mode & 0o777 == 0o640
    assert module.sync(layout, write=True) == "in-sync"
    assert not list(dest.parent.glob(".url-policy-*"))


def test_missing_mirror_is_an_error(layout):
    (layout / "browser/url_policy.py").unlink()
    with pytest.raises(ValueError):
        module.sync(layout, write=True)


def test_symlink_refused_without_modifying_target(layout):
    target = layout / "target"
    target.write_text("untouched", encoding="utf-8")
    mirror = layout / "browser/url_policy.py"
    mirror.unlink()
    mirror.symlink_to(target)
    with pytest.raises(ValueError):
        module.sync(layout, write=True)
    assert target.read_text(encoding="utf-8") == "untouched"
