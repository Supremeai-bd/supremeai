"""supabase-py v2 client SYNC — `await <query>.execute()` বাগের regression guard (#1580 খ).

বাংলা মন্তব্য: `create_client` sync; `.execute()` একটি সাধারণ APIResponse দেয় — তাতে `await`
করলে TypeError, আর চারপাশের `except` সেটা গিলে ফেলে লেখা চুপচাপ হারায়। এখানে
(১) আসল কোডপথ strictly-sync fake দিয়ে চালিয়ে দেখা হয় DB সত্যিই ব্যবহার হয়, (২) AST স্ক্যান
নিশ্চিত করে কোথাও আবার `await ....table(...)....execute()` ফিরে আসেনি।
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]

# বাংলা: client inject করা হয় (prod constructor নেই) ও টেস্ট contract async fake — sync
# client-এর প্রমাণিত বাগ নয়; তাই সচেতনভাবে বাদ (#1580 claim 7403169313)।
# #2567: core/ → apps/core/ — allowlist পথও repo-root-relative, নইলে
# restructure-পরে ছাড় মিলে যায় ও injected-client ফাইল ভুল-অফেন্ডার হয়।
_INJECTED_CLIENT_ALLOWLIST = {"apps/core/database/db_repository.py"}


class _SyncResult:
    """Plain (non-awaitable) result — `await` করলে TypeError, ঠিক আসল APIResponse-এর মতো।"""

    def __init__(self, data: Any):
        self.data = data
        self.count = None


class _SyncQuery:
    def __init__(self, table: _SyncTable, op: str = "select", payload: Any = None):
        self._table, self._op, self._payload = table, op, payload

    def __getattr__(self, name):  # select/eq/order/... chain
        return lambda *a, **k: self

    def execute(self) -> _SyncResult:
        self._table.calls.append((self._op, self._payload))
        return _SyncResult(self._table.rows)


class _SyncTable:
    def __init__(self, rows):
        self.rows = rows
        self.calls: list[tuple[str, Any]] = []

    def select(self, *a, **k):
        return _SyncQuery(self, "select")

    def insert(self, payload, *a, **k):
        return _SyncQuery(self, "insert", payload)

    def upsert(self, payload, *a, **k):
        return _SyncQuery(self, "upsert", payload)

    def update(self, payload, *a, **k):
        return _SyncQuery(self, "update", payload)

    def delete(self, *a, **k):
        return _SyncQuery(self, "delete")


class _SyncClient:
    def __init__(self, rows=None):
        self.tables: dict[str, _SyncTable] = {}
        self._rows = rows if rows is not None else []

    def table(self, name: str) -> _SyncTable:
        return self.tables.setdefault(name, _SyncTable(self._rows))


@pytest.mark.asyncio
async def test_tenant_admin_crud_reaches_sync_supabase(monkeypatch):
    from api.routes import tenant_admin

    row = {"tenant_id": "t-1", "tier": "pro"}
    client = _SyncClient(rows=[row])
    monkeypatch.setattr(tenant_admin, "_get_db", lambda: client)
    monkeypatch.setattr(tenant_admin, "_local_store", {"tenants": []})

    assert await tenant_admin._db_list_tenants() == [row]
    assert await tenant_admin._db_get_tenant("t-1") == row
    assert await tenant_admin._db_upsert_tenant({"tenant_id": "t-2"}) is True
    assert await tenant_admin._db_delete_tenant("t-2") is True

    ops = [op for op, _ in client.tables["tenant_limits"].calls]
    assert ops == ["select", "select", "upsert", "delete"]
    # বাংলা: DB সফল হলে local fallback-এ কিছু লেখা হয় না (আগে TypeError → সবসময় local)।
    assert tenant_admin._local_store["tenants"] == []


@pytest.mark.asyncio
async def test_artifact_spoke_persists_with_sync_client(monkeypatch):
    from core.orchestration import capability_adapters

    import database.supabase_client as supabase_client_mod

    client = _SyncClient(rows=[{"id": "a-1"}])

    class _Db:
        pass

    db = _Db()
    db.client = client
    monkeypatch.setattr(supabase_client_mod, "get_db", lambda: db)

    command = type(
        "Cmd",
        (),
        {
            "user_id": "u",
            "metadata": {"content": "print(1)", "title": "t"},
            "conversation_id": "c",
            "tenant_id": "ten",
            "project_id": "p",
            "message": "print(1)",
        },
    )()
    try:
        out = await capability_adapters.artifact_handler(command)
    except (AttributeError, KeyError, TypeError) as exc:  # pragma: no cover - diagnostic
        pytest.fail(f"artifact spoke failed with a sync client: {exc!r}")
    assert out["status"] == "created"
    assert client.tables["artifacts"].calls[0][0] == "insert"


def test_no_await_on_sync_supabase_execute_anywhere():
    files = subprocess.check_output(["git", "ls-files", "*.py"], cwd=REPO_ROOT, text=True).split()
    offenders = []
    for rel in files:
        if "/tests/" in rel or rel.startswith("tests/") or rel in _INJECTED_CLIENT_ALLOWLIST:
            continue
        try:
            tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        for node in ast.walk(tree):
            call = node.value if isinstance(node, ast.Await) else None
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "execute"
                and ".table(" in ast.unparse(call)
            ):
                offenders.append(f"{rel}:{node.lineno}")
    assert not offenders, (
        "supabase-py v2 client sync — `await ...execute()` TypeError দেয়; "
        f"`await asyncio.to_thread(<query>.execute)` ব্যবহার করুন: {offenders}"
    )
