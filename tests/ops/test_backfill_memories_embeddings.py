"""Tests for the public.memories embedding backfill script."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "ops"
    / "maintenance"
    / "backfill_memories_embeddings.py"
)


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "backfill_memories_embeddings", _SCRIPT
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def backfill():
    return _load_script()


class _UpdateResult:
    def __init__(self, data):
        self.data = data


class _MemoriesTable:
    def __init__(self, rows, updates):
        self._rows = rows
        self._updates = updates
        self._payload = None
        self._column = None
        self._value = None

    def select(self, *args, **kwargs):
        return self

    def is_(self, *args, **kwargs):
        return self

    def order(self, *args, **kwargs):
        return self

    def range(self, *args, **kwargs):
        return self

    def update(self, payload):
        self._payload = payload
        return self

    def eq(self, column, value):
        self._column = column
        self._value = value
        return self

    def execute(self):
        if self._payload is not None:
            self._updates.append((self._payload, self._column, self._value))
            return _UpdateResult([{}])
        rows, self._rows = self._rows, []
        return _UpdateResult(rows)


class _FakeClient:
    def __init__(self, rows):
        self._rows = rows
        self.updates = []

    def table(self, name):
        assert name == "memories"
        return _MemoriesTable(self._rows, self.updates)


def test_dry_run_does_not_write(backfill, monkeypatch):
    calls = {"n": 0}

    def embed(text):
        calls["n"] += 1
        return [0.1] * 384

    monkeypatch.setattr(backfill, "embed_content", embed)
    client = _FakeClient([{"id": "a", "content": "first"}])
    summary = backfill.run(client, batch_size=10, dry_run=True)
    assert summary["processed"] == 1
    assert summary["failed"] == 0
    assert client.updates == []
    assert calls["n"] == 0  # dry-run never calls the embedding provider


def test_apply_updates_embedding(backfill, monkeypatch):
    monkeypatch.setattr(backfill, "embed_content", lambda text: [0.2] * 384)
    client = _FakeClient([{"id": "a", "content": "first"}])
    summary = backfill.run(client, batch_size=10, dry_run=False)
    assert summary["processed"] == 1
    assert client.updates == [({"embedding": [0.2] * 384}, "id", "a")]


def test_limit(backfill, monkeypatch):
    monkeypatch.setattr(backfill, "embed_content", lambda text: [0.3] * 384)
    client = _FakeClient(
        [{"id": "a", "content": "first"}, {"id": "c", "content": "third"}]
    )
    summary = backfill.run(client, limit=1, batch_size=10, dry_run=False)
    assert summary["processed"] == 1
    assert len(client.updates) == 1


def test_empty_content_is_skipped(backfill, monkeypatch):
    monkeypatch.setattr(backfill, "embed_content", lambda text: [0.3] * 384)
    client = _FakeClient([{"id": "a", "content": "first"}, {"id": "b", "content": ""}])
    summary = backfill.run(client, batch_size=10, dry_run=False)
    assert summary["processed"] == 1
    assert summary["skipped"] == 1
    assert len(client.updates) == 1


def test_embedding_failure_is_isolated(backfill, monkeypatch):
    calls = {"n": 0}

    def embed(text):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("provider down")
        return [0.4] * 384

    monkeypatch.setattr(backfill, "embed_content", embed)
    client = _FakeClient(
        [
            {"id": "a", "content": "first"},
            {"id": "b", "content": "second"},
        ]
    )
    summary = backfill.run(client, batch_size=10, dry_run=False)
    assert summary["processed"] == 1
    assert summary["failed"] == 1
    assert len(client.updates) == 1
