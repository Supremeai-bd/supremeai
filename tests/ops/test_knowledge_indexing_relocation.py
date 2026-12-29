"""Contract checks for #2297 R3 Batch 1a/1b relocation into ``core.knowledge``."""
# বাংলা মন্তব্য (#2297 R3-1a/1b): ৫টি knowledge/indexing মডিউলের canonical অবস্থান,
# thin sys.modules alias identity, এবং public API অক্ষুণ্ণ থাকার যাচাই।
from __future__ import annotations

import importlib
from pathlib import Path
from unittest.mock import MagicMock

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE_DIR = REPO_ROOT / "apps" / "core" / "knowledge"

BATCH_1_EXPORTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("code_indexer", ("CodeIndexer", "get_repo_map")),
    ("markdown_indexer", ("MarkdownIndexer",)),
    ("context_synthesizer", ("ContextStage", "BudgetLimits", "ContextSynthesizer")),
    ("unified_memory", ("MEMORY_DISTILL_ENV", "MEMORY_DISTILL_MIN_CONTENT_CHARS", "MEMORY_DISTILL_SYSTEM_PROMPT", "UnifiedMemoryInterface", "distill_content", "unified_memory")),
    ("embeddings", ("EmbeddingEngine", "_PG_DIM", "_STOPWORDS", "embed_for_pgvector", "embed_query", "get_cache_stats", "get_local_encoder", "hash_vectorize", "local_embed", "remote_embed_cf")),
)


@pytest.mark.parametrize("stem,exports", BATCH_1_EXPORTS)
def test_batch_1_alias_resolves_to_canonical_knowledge_module(stem, exports):
    # বাংলা মন্তব্য: legacy import যেন হুবহু একই module object দেয় (monkeypatch সুরক্ষা)।
    shim = importlib.import_module(f"core.{stem}")
    target = importlib.import_module(f"core.knowledge.{stem}")
    assert shim is target
    assert Path(target.__file__).resolve() == (KNOWLEDGE_DIR / f"{stem}.py").resolve()
    missing = [name for name in exports if not hasattr(target, name)]
    assert not missing, f"core.knowledge.{stem} missing exports: {missing}"


def test_context_synthesizer_and_code_indexer_behave_via_both_paths(tmp_path):
    from core.context_synthesizer import ContextStage as LegacyStage
    from core.context_synthesizer import ContextSynthesizer as LegacySynth
    from core.knowledge.code_indexer import CodeIndexer
    from core.knowledge.context_synthesizer import ContextStage, ContextSynthesizer

    assert LegacyStage is ContextStage and LegacySynth is ContextSynthesizer
    oversized = "x" * 5000
    clipped = ContextSynthesizer.fit_context(ContextStage.STAGE1_DISCOVERY, oversized)
    assert "TRUNCATED" in clipped and len(clipped) < len(oversized)

    sample = tmp_path / "demo.py"
    sample.write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    rendered = CodeIndexer(root_dir=str(tmp_path)).render_repo_map(budget_chars=500)
    assert "greet" in rendered


def test_embedding_stopwords_split_preserves_exact_vocabulary():
    from core.knowledge import _embedding_stopwords as sw

    assert isinstance(sw.STOPWORDS, frozenset)
    assert len(sw.STOPWORDS) == 157
    assert {"the", "and", "এবং", "কিভাবে"}.issubset(sw.STOPWORDS)
    assert all(w == w.strip() and " " not in w for w in sw.STOPWORDS)


def test_unified_memory_legacy_store_delegates_to_shared_helper():
    from core.knowledge.unified_memory import UnifiedMemoryInterface

    iface = object.__new__(UnifiedMemoryInterface)
    iface.long_term_memory = MagicMock()
    payload = "alpha-" * 60
    assert iface.store_long_term_memory("s1", "agent", "task", payload, {"k": 1}, "u1") is True
    iface.long_term_memory.store_memory.assert_called_once_with(
        file_path="s1",
        content=payload,
        summary=payload[:200],
        structure="{}",
        session_id="s1",
        agent_type="agent",
        task_type="task",
        metadata={"k": 1},
        user_id="u1",
    )
    iface.long_term_memory.store_memory.side_effect = RuntimeError("db down")
    assert iface.store_long_term_memory("s1", "agent", "task", "hi") is False
