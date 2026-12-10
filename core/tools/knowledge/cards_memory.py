from __future__ import annotations

try:
    from tools.knowledge.cards import ToolKnowledgeCard
except ImportError:
    from .cards import ToolKnowledgeCard

# বাংলা মন্তব্য: MEMORY ক্যাটাগরির কার্ড-ডেটা; মূল order index অক্ষত রাখা হয়েছে.


def _build_memory_cards_1() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            10,
            ToolKnowledgeCard(
                tool_id="knowledge_os.knowledge_quarantine",
                tool_name="Knowledge OS — Quarantine Gate",
                category="MEMORY",
                file_path="tools/knowledge_os/supremeai_knowledge_os/knowledge_quarantine.py",  # NOTE: module not yet scaffolded — file will be created in Phase 3.2
                intent_triggers=[
                    "quarantine knowledge",
                    "isolate suspicious",
                    "sandbox knowledge",
                    "verify before admit",
                    "trust check",
                    "safety gate",
                    "hold for review",
                ],
                cognitive_intents=["REPAIR", "FEATURE_SYNTHESIS"],
                description="Holds newly discovered knowledge in quarantine before admission to ai_memory. Applies trust scoring threshold checks, prevents unverified external knowledge from corrupting the memory store.",
                when_to_use="Always run after discovery_fabric and before truth_hierarchy. Required gatekeeper.",
                when_not_to_use="Not for runtime code analysis.",
                inputs=["knowledge_item: dict", "trust_threshold: float (default 0.70)"],
                outputs=["QuarantineResult: PASSED | HELD | REJECTED with reason"],
                chain_before=["engine.discovery_fabric.trust_engine"],
                chain_after=["knowledge_os.truth_hierarchy"],
                cli_example="from supremeai_knowledge_os.knowledge_quarantine import KnowledgeQuarantine; KnowledgeQuarantine().evaluate(item)",
                confidence_weight=0.95,
                cost_tokens="zero",
                requires_network=False,
                tags=["quarantine", "safety", "trust", "offline"],
            ),
        ),
    ]


def _build_memory_cards_2() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            11,
            ToolKnowledgeCard(
                tool_id="knowledge_os.truth_hierarchy",
                tool_name="Knowledge OS — Truth Hierarchy",
                category="MEMORY",
                file_path="tools/knowledge_os/supremeai_knowledge_os/truth_hierarchy.py",
                intent_triggers=[
                    "establish truth",
                    "rank knowledge",
                    "highest confidence",
                    "verified fact",
                    "conflicting information",
                    "canonical answer",
                    "authoritative source",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS", "AUDIT_RADAR"],
                description="Establishes a ranked truth hierarchy among multiple knowledge candidates. Resolves conflicts using authority, evidence quality, freshness, and reproducibility scoring to identify the single most reliable answer.",
                when_to_use="After quarantine passes, before admitting to permanent ai_memory.",
                when_not_to_use="Not for runtime code patching.",
                inputs=["candidates: list[dict]"],
                outputs=["TruthHierarchyResult: top_candidate, confidence, conflicts_resolved"],
                chain_before=["knowledge_os.knowledge_quarantine"],
                chain_after=[
                    "memory.ai_memory ingestion",
                    "intelligence_extensions.skill_distiller",
                ],
                cli_example="from supremeai_knowledge_os.truth_hierarchy import TruthHierarchy; TruthHierarchy().resolve(candidates)",
                confidence_weight=0.93,
                cost_tokens="zero",
                requires_network=False,
                tags=["truth", "conflict-resolution", "authority", "offline"],
            ),
        ),
    ]


def _build_memory_cards_3() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            21,
            ToolKnowledgeCard(
                tool_id="lifecycle.tool_knowledge_injector_self",
                tool_name="Tool Knowledge Injector — Self-Documentation & Re-Injection Policy",
                category="MEMORY",
                file_path="tools/tool_knowledge_injector.py",
                intent_triggers=[
                    "when to re-inject knowledge",
                    "update knowledge cards",
                    "knowledge injector run",
                    "inject new tool knowledge",
                    "add tool to memory",
                    "update ai memory tool registry",
                    "knowledge card refresh",
                    "tool registry update",
                    "re-inject after adding tool",
                    "knowledge injector schedule",
                    "when to run injector",
                    "tool card update policy",
                ],
                cognitive_intents=["EVOLUTION", "AUDIT_RADAR"],
                description=(
                    "Re-injection policy for tool_knowledge_injector.py:\n\n"
                    "DRY-RUN (no flags) — always safe:\n"
                    "  When: Adding a new tool/module, previewing existing cards, verifying card content.\n"
                    "  Command: python tools/tool_knowledge_injector.py\n\n"
                    "LIVE INJECT (--inject):\n"
                    "  When: New tool passes governance + tests + CI green.\n"
                    "  When: Existing tool behavior significantly changed (new inputs/outputs/chain).\n"
                    "  When: After Phase milestone completion (Phase 2→3, 3→4 etc.).\n"
                    "  Command: python tools/tool_knowledge_injector.py --inject\n\n"
                    "INJECT + VERIFY (--inject --verify):\n"
                    "  When: First-time setup of ai_memory pgvector schema.\n"
                    "  When: After Supabase migration or vector store reset.\n"
                    "  When: Monthly scheduled re-injection to refresh embeddings.\n"
                    "  Command: python tools/tool_knowledge_injector.py --inject --verify\n\n"
                    "EXPORT (--export file.json):\n"
                    "  When: Debugging card content without touching DB.\n"
                    "  When: Pre-migration backup of knowledge registry.\n"
                    "  Command: python tools/tool_knowledge_injector.py --export reports/knowledge_cards.json\n\n"
                    "WARNING: Do NOT re-inject on every commit — duplicates create redundant pgvector rows.\n"
                    "Only inject when tool registry actually changes."
                ),
                when_to_use="Run after adding/modifying Crown Jewel tools, after phase milestones, or monthly. Always dry-run first to preview.",
                when_not_to_use="Do not run if pgvector schema is not set up (Supabase ai_memory table must exist first).",
                inputs=[
                    "--inject (optional)",
                    "--verify (optional)",
                    "--export <path> (optional)",
                    "--json (optional)",
                ],
                outputs=[
                    "Injection summary: INJECTED/SKIPPED/FAILED counts",
                    "Recall verification results (if --verify)",
                ],
                chain_before=[],
                chain_after=["memory.ai_memory ingestion"],
                cli_example=(
                    "python tools/tool_knowledge_injector.py                     # dry-run preview\n"
                    "python tools/tool_knowledge_injector.py --inject             # live inject\n"
                    "python tools/tool_knowledge_injector.py --inject --verify    # inject + verify recall\n"
                    "python tools/tool_knowledge_injector.py --export reports/knowledge_cards_backup.json"
                ),
                confidence_weight=0.99,
                cost_tokens="zero",
                requires_network=False,
                tags=[
                    "knowledge-injector",
                    "self-doc",
                    "re-injection-policy",
                    "memory-update",
                    "tool-registry",
                ],
            ),
        ),
    ]


def _build_memory_cards_4() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            40,
            ToolKnowledgeCard(
                tool_id="autonomy.knowledge_ingestor",
                tool_name="Autonomy — Knowledge Ingestor (External Knowledge Intake with Provenance)",
                category="MEMORY",
                file_path="tools/autonomy/tools/knowledge_ingestor.py",
                intent_triggers=[
                    "ingest external knowledge",
                    "add knowledge from file",
                    "knowledge intake",
                    "record new knowledge",
                    "knowledge provenance",
                    "authority score knowledge",
                    "sha256 knowledge record",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS"],
                description=(
                    "Ingests external knowledge from a file into a structured knowledge record. "
                    "Computes SHA-256 content hash for deduplication and integrity. "
                    "Records authority score, provenance, and ingestion timestamp. "
                    "Output is a knowledge_record.json ready for quarantine -> truth_hierarchy -> ai_memory pipeline."
                ),
                when_to_use="When adding external knowledge (documentation, research papers, design docs) into the ai_memory pipeline. Always pair with knowledge_quarantine afterwards.",
                when_not_to_use="Not for ingesting code — use source_scout + trust_engine for code.",
                inputs=[
                    "--source: str (file path)",
                    "--title: str",
                    "--authority: float (0-1, default 0.8)",
                ],
                outputs=[
                    "knowledge_record.json: {id, title, authority, content_sha256, claims, provenance}"
                ],
                chain_before=[],
                chain_after=["knowledge_os.knowledge_quarantine", "knowledge_os.truth_hierarchy"],
                cli_example="python tools/autonomy/tools/knowledge_ingestor.py --source docs/architecture.md --title 'Architecture Overview' --authority 0.9",
                confidence_weight=0.87,
                cost_tokens="zero",
                requires_network=False,
                tags=["knowledge", "ingestor", "external", "provenance", "sha256", "offline"],
            ),
        ),
    ]


def _build_memory_cards_5() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            46,
            ToolKnowledgeCard(
                tool_id="intelligence.memory_curator",
                tool_name="Intelligence — Memory Curator (Vector Store Health Manager)",
                category="MEMORY",
                file_path="tools/intelligence_extensions/supremeai_intelligence/memory_curator.py",
                intent_triggers=[
                    "curate ai memory",
                    "prune vector store",
                    "clean ai memory",
                    "remove stale knowledge",
                    "memory organization",
                    "memory health check",
                    "deduplicate vector store",
                    "memory pruning monthly",
                ],
                cognitive_intents=["EVOLUTION", "AUDIT_RADAR"],
                description=(
                    "Curates and prunes the ai_memory vector store to maintain quality. "
                    "Operations: remove stale/expired knowledge, deduplicate semantically similar entries, "
                    "re-rank by recency and usage, archive low-confidence items. "
                    "Prevents memory bloat and recall quality degradation over time."
                ),
                when_to_use="Run monthly or when ai_memory query quality degrades. Run after bulk knowledge injection to clean up duplicates.",
                when_not_to_use="Do not run during active AI request processing — read-write conflicts.",
                inputs=[
                    "staleness_days: int (default 90)",
                    "similarity_threshold: float (default 0.95)",
                ],
                outputs=["CurationReport: {pruned_count, deduplicated_count, archived_count}"],
                chain_before=[],
                chain_after=["memory.ai_memory ingestion"],
                cli_example="from supremeai_intelligence.memory_curator import MemoryCurator; MemoryCurator().curate(staleness_days=90)",
                confidence_weight=0.88,
                cost_tokens="zero",
                requires_network=False,
                tags=["memory", "curator", "prune", "deduplicate", "stale", "health", "monthly"],
            ),
        ),
    ]


def build_memory_cards() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        *_build_memory_cards_1(),
        *_build_memory_cards_2(),
        *_build_memory_cards_3(),
        *_build_memory_cards_4(),
        *_build_memory_cards_5(),
    ]
