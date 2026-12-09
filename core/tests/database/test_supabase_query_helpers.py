"""supabase_query_helpers: degrade-gracefully semantics preserved after de-duplication.

বাংলা মন্তব্য: mixin-গুলোর আগের হুবহু try/except ব্লক এই helper-এ একীভূত হয়েছে;
তাই আগের তিনটি চুক্তি এখানে পিন করা — client নেই → কোনো কল নয়; সফল → আগের মান;
ব্যর্থ → raise নয়, আগের fallback (None / [] / False)।
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

from core.database import supabase_query_helpers as h


def _boom():
    raise RuntimeError("db down")


def test_unconfigured_client_never_calls():
    run = MagicMock()
    assert h.first_row(None, run) is None
    assert h.all_rows(None, run) == []
    assert h.service_write(None, "x", run) is False
    assert h.service_insert(None, "x", "t", {"a": 1}, stamp="ts") is False
    run.assert_not_called()


def test_success_values_match_previous_inline_code():
    assert h.first_row(object(), lambda: SimpleNamespace(data=[{"id": 1}, {"id": 2}])) == {"id": 1}
    assert h.first_row(object(), lambda: SimpleNamespace(data=[])) is None
    assert h.all_rows(object(), lambda: SimpleNamespace(data=None)) == []
    assert h.service_write(object(), "x", lambda: None) is True


def test_failures_degrade_instead_of_raising():
    assert h.first_row(object(), _boom) is None
    assert h.all_rows(object(), _boom) == []
    assert h.service_write(object(), "x", _boom) is False


def test_service_insert_copies_row_and_defaults_stamp():
    client = MagicMock()
    row = {"a": 1}
    assert h.service_insert(client, "x", "learning_events", row, stamp="ts") is True
    client.table.assert_called_once_with("learning_events")
    sent = client.table.return_value.insert.call_args.args[0]
    assert sent["a"] == 1 and "ts" in sent
    assert row == {"a": 1}  # caller's dict is never mutated


def test_service_upsert_and_active_rows_query_shape():
    client = MagicMock()
    assert h.service_upsert(client, "x", "skill_metrics", {"k": 1}, "window_start,skill_id")
    client.table.return_value.upsert.assert_called_once_with(
        {"k": 1}, on_conflict="window_start,skill_id"
    )
    chain = client.table.return_value.select.return_value.eq.return_value.order.return_value
    chain.execute.return_value = SimpleNamespace(data=[{"name": "g"}])
    assert h.active_rows_by_priority(client, "guardrails") == [{"name": "g"}]
    client.table.return_value.select.return_value.eq.assert_called_once_with("is_active", True)
