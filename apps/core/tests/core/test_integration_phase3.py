import importlib.util
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

from core.llm.llm_gateway import llm_gateway


@pytest.fixture(autouse=True)
def _scoped_litellm(monkeypatch):
    """`@patch("litellm.acompletion")`-এর জন্য importable litellm — শুধু এই টেস্টের সময়।

    বাংলা মন্তব্য (#1580): litellm lock-ফাইলে নেই (CI-তেও নেই)। এই টেস্ট আগে কেবল
    test_embeddings_coverage-এর session-wide `sys.modules["litellm"]=MagicMock()` লিকের
    জোরে পাস করত; সেই লিক সরানোয় এখানে scoped fake — আসল package থাকলে সেটিই ব্যবহৃত।
    """
    if importlib.util.find_spec("litellm") is None:
        fake = types.ModuleType("litellm")
        fake.acompletion = None  # placeholder; the test's patch replaces it
        monkeypatch.setitem(sys.modules, "litellm", fake)


@pytest.fixture
def mock_db_integration():
    db = MagicMock()
    doc_ref_budget = MagicMock()
    snapshot_budget = MagicMock()
    snapshot_budget.exists = True
    snapshot_budget.to_dict.return_value = {"monthly_limit": 10.0, "spent_amount": 0.0}
    doc_ref_budget.get.return_value = snapshot_budget

    doc_ref_fixes = MagicMock()

    def collection_side_effect(path):
        col_mock = MagicMock()
        if "budget" in path:
            col_mock.document.return_value = doc_ref_budget
        elif "fixes" in path:
            col_mock.document.return_value = doc_ref_fixes
        return col_mock

    db.collection.side_effect = collection_side_effect
    return db, doc_ref_fixes


@pytest.mark.asyncio
@patch("core.llm.llm_gateway.get_firestore_db")
@patch("litellm.acompletion")
async def test_llm_gateway_self_healer_integration(
    mock_acompletion, mock_get_firestore_db, mock_db_integration
):
    db, doc_ref_fixes = mock_db_integration
    mock_get_firestore_db.return_value = db

    # Force acompletion to fail
    mock_acompletion.side_effect = Exception("LiteLLM RateLimitError")

    with pytest.raises(Exception, match="LiteLLM RateLimitError"):
        await llm_gateway.acompletion(
            prompt="Hello unique integration test prompt",
            model="openai/gpt-3.5-turbo",
            tenant_id="tenant-integration",
        )

    # Verify SelfHealer was called and pending_review is saved
    doc_ref_fixes.set.assert_called_once()
    payload = doc_ref_fixes.set.call_args[0][0]

    assert payload.get("status") == "pending_review"
    assert "LiteLLM RateLimitError" in payload.get("error_pattern", "")
    assert "core.llm_gateway" in payload.get("dependency_tree", [])
