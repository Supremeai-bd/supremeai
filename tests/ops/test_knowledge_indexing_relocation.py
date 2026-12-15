"""Contract checks for #2297 R3 Batch 1a relocation into ``core.knowledge``."""
# বাংলা মন্তব্য (#2297 R3-1a): ৩টি knowledge/indexing মডিউলের canonical অবস্থান,
# thin sys.modules alias identity, এবং public API অক্ষুণ্ণ থাকার যাচাই।
from __future__ import annotations

import importlib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE_DIR = REPO_ROOT / "core" / "knowledge"

BATCH_1A_EXPORTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("code_indexer", ("CodeIndexer", "get_repo_map")),
    ("markdown_indexer", ("MarkdownIndexer",)),
    ("context_synthesizer", ("ContextStage", "BudgetLimits", "ContextSynthesizer")),
)


@pytest.mark.parametrize("stem,exports", BATCH_1A_EXPORTS)
def test_batch_1a_alias_resolves_to_canonical_knowledge_module(stem, exports):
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
