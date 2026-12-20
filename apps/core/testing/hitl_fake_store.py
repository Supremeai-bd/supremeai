"""core/testing/hitl_fake_store.py — shared offline fake for the HITL store contract.

বাংলা: HITL engine/bridge-এর offline টেস্ট একই fake Firestore contract দরকার
(``.client`` + ``collection().document()`` + CAS transaction)। একসময়
``core/tests/hitl/test_hitl_approval_contract.py`` আর stateful-actions T2
টেস্ট দুটোতেই কপি ছিল — anti-duplication guard সঠিকভাবেই ধরেছিল; এখন একমাত্র
বাসা এখানে। Contract shape (``_FakeShim``) = hitl_admin-এর ``_ClientShim``।
"""
from __future__ import annotations

from typing import Any


class FakeDocument:
    def __init__(self, store: FakeStore, path: str):
        self._store = store
        self._path = path
        self.exists = path in store._docs
        self._data: dict[str, Any] = dict(store._docs.get(path, {}))

    def set(self, data: dict[str, Any]) -> None:
        self._store._docs[self._path] = dict(data)
        self._store.version += 1

    def update(self, data: dict[str, Any]) -> None:
        self._store._docs.setdefault(self._path, {}).update(data)
        self._store.version += 1

    def get(self) -> FakeDocument:
        self.exists = self._path in self._store._docs
        self._data = dict(self._store._docs.get(self._path, {}))
        if self._store.intercept is not None:
            self._data = self._store.intercept(self._path, self._data) or self._data
        return self

    def to_dict(self) -> dict[str, Any]:
        return dict(self._data)


class FakeTransaction:
    def __init__(self, store: FakeStore):
        self._store = store
        self._ops: list[tuple[FakeDocument, dict[str, Any]]] = []
        self._seen_version: int | None = None

    def get(self, doc_ref: FakeDocument) -> FakeDocument:
        self._seen_version = self._store.version
        return doc_ref.get()

    def update(self, doc_ref: FakeDocument, fields: dict[str, Any]) -> None:
        self._ops.append((doc_ref, dict(fields)))

    def commit(self) -> None:
        if self._seen_version is not None and self._store.version != self._seen_version:
            raise RuntimeError("concurrent modification — transaction aborted (fake CAS)")
        for doc_ref, fields in self._ops:
            doc_ref.update(fields)


class FakeCollection:
    def __init__(self, store: FakeStore, name: str):
        self._store = store
        self._name = name

    def document(self, doc_id: str) -> FakeDocument:
        return FakeDocument(self._store, f"{self._name}/{doc_id}")

    def where(self, field: str, op: str, value: Any) -> FakeQuery:
        return FakeQuery(self._store, self._name, {field: value})

    def order_by(self, field: str, direction: str | None = None) -> FakeQuery:  # noqa: ARG002
        return FakeQuery(self._store, self._name, {})

    def limit(self, n: int) -> FakeQuery:  # noqa: ARG002
        return FakeQuery(self._store, self._name, {})


class FakeQuery:
    def __init__(self, store: FakeStore, name: str, filters: dict[str, Any]):
        self._store = store
        self._name = name
        self._filters = filters

    def limit(self, n: int) -> FakeQuery:  # noqa: ARG002
        return self

    def stream(self) -> list[FakeDocument]:
        out: list[FakeDocument] = []
        for path in self._store._docs:
            if not path.startswith(f"{self._name}/"):
                continue
            data = self._store._docs[path]
            if all(data.get(k) == v for k, v in self._filters.items()):
                out.append(FakeDocument(self._store, path))
        return out


class FakeClient:
    def __init__(self, store: FakeStore):
        self._store = store

    def collection(self, name: str) -> FakeCollection:
        return FakeCollection(self._store, name)

    def transaction(self) -> FakeTransaction:
        return FakeTransaction(self._store)


class FakeClientNoTransaction:
    """Store without transaction support — exercises the read-guarded fallback."""

    def __init__(self, store: FakeStore):
        self._store = store

    def collection(self, name: str) -> FakeCollection:
        return FakeCollection(self._store, name)


class FakeStore:
    def __init__(self, client: Any | None = None) -> None:
        self._docs: dict[str, dict[str, Any]] = {}
        self.version: int = 0
        # test hook: mutate/replace the read snapshot (simulates a concurrent writer)
        self.intercept: Any = None
        self.client = client if client is not None else FakeClient(self)


class FakeShim:
    """HITLEngine db contract (hitl_admin's _ClientShim shape)."""

    def __init__(self, store: FakeStore):
        self.client = store.client
