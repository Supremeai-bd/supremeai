# MEMORY Cluster Ownership & Write-Path Map (#1093)

> AST import-walk evidence (grep নয়) — রায়-ভিত্তিক একক সত্য। চুক্তি-টেস্ট:
> `core/tests/memory/test_memory_ownership_1093.py`।
> Snapshot: main `0dc60f5` · 2026-12-04 · agent paykaribazaronline

## ১. Importer map (production, AST-নির্দিষ্ট)

| মডিউল | লাইন | prod importer | রায় |
|---|---|---|---|
| `core/memory/episodic_memory.py` | ২৮৬ | reasoning_orchestrator, self_reflection, synthetic_data_pipeline, cognitive_pipeline_dispatcher, mcp_server, scripts/agents | **KEEP** — সবচেয়ে ভারী-ব্যবহৃত অভিজ্ঞতা-স্টোর |
| `core/memory/chromadb_store.py` | ২৩০ | rag_pipeline, knowledge_qa, knowledge_base_indexer, mcp_server, episodic_memory, scripts ×২ | **KEEP** — vector/RAG ব্যাকএন্ড |
| `core/memory/supabase_store.py` | ৪৬৯ | living_brain, mcp_server (+SQLite fallback) | **KEEP** — relational ব্যাকএন্ড |
| `core/memory/sqlite_store.py` | ১১৮ | billing cost_auditor, supabase_store fallback | **KEEP** — local/fallback ব্যাকএন্ড |
| `core/unified_memory.py` | ২৯৮ | syncguard_agent, unified_memory_api, browser _health | **KEEP** — facade API (নিচে) |
| `core/memory_manager.py` | ২৬১ | startup/agents, self_evolution_agent | **KEEP** — free-tier budget/middleware (নিচে) |
| `core/memory/long_term_memory.py` | ১৭২ | reasoning_orchestrator, mcp_channel, playwright_agent | **KEEP** — embed-backed store (নিচে) |
| `core/memory/ssot_adapter.py` | ২২৫ | memory_service, supabase_store | **KEEP** — SSOT dual-write (নিচে) |
| `core/memory/context_tiers.py` | ৬৬৭ | **০ prod** (নিজস্ব spec-test ছাড়া) | **designed-not-wired** — নিচে |

## ২. তিন "ম্যানেজার" = তিন স্তর (issue-র গোষ্ঠী B-র সিদ্ধান্ত)

| নাম | স্তর | সারফেস | ভূমিকা |
|---|---|---|---|
| `FreeTierMemoryManager` (`core/memory_manager.py`) | budget/middleware | `get_memory_manager()` singleton, `MemoryAwareMiddleware`, `memory_aware` | free-tier কোটা/সচেতন ব্যবস্থাপনা — HTTP-মিডলওয়্যার ইন্টিগ্রেশন |
| `UnifiedMemoryInterface` (`core/unified_memory.py`) | পাবলিক facade API | store/query long+short-term, save/load checkpoint, `distill_content` | একক প্রবেশপথ — syncguard/unified_memory_api এটাই ব্যবহার করে |
| `LongTermMemory` + নিজস্ব `MemoryManager` (`core/memory/long_term_memory.py`) | embed-backed দীর্ঘমেয়াদি স্টোর | `_run_embed` + MemoryManager | embedding-ভিত্তিক দীর্ঘমেয়াদি ভাণ্ডার |

**নাম-ধাঁধা স্পষ্ট:** `long_term_memory.MemoryManager` ≠ `core/memory_manager.FreeTierMemoryManager` — ভিন্ন ক্লাস, ভিন্ন দায়িত্ব (contract-টেস্ট §২ পিন করে)। কেবল নাম-মিলে রিফ্যাক্টর = ব্যর্থতা।

**রায়: MERGE নয়।** তিনটি ভিন্ন স্তর — ক্যাশ-বনাম-স্টোর-বনাম-টিয়ার যুক্তি এখানেও প্রযোজ্য (issue-র স্বয়ং নির্দেশ)।

## ৩. Write-path মানচিত্র (G5.2b-পরবর্তী)

- **`public.memories` = SSOT** — sidecar `save_memory` চুক্তির mirror: PII-strip আগে, owner_id deterministic uuid5 (tenant-isolated), kind ∈ fact|decision|task|preference|contact|doc_chunk, **status সর্বদা `candidate`** (HITL confirm পরে), **fail-open** (error → `{"success": False}`, প্রাইমারি write কখনো regress নয়)।
- `core/memory/ssot_adapter.py` — রুট-লেকে dual-write প্রবেশ (`dual_write_route_memory`, `dual_write_learned_fact`); ব্যবহারকারী: memory_service, supabase_store।
- প্রাইমারি (legacy চালু): `learned_facts` + `conversations` (supabase_store সরাসরি), `ai_memory` (আগের writer `scripts/ai/memory_write.py` ২০২৬-১২ dead-code অডিটে মোছা হয়েছে; বিকল্প MCP Tower memory tools + `core.memory`)।
- **শূন্য-লার্নিং root-cause (issue-র লাইভ প্রমাণ)**: সমান্তরাল write-path — এখন SSOT-adapter দিক নিষ্পত্তি করে; **wiring completeness + zero-learning fix আলাদা acceptance** (এই slice রায়/মানচিত্র/চুক্তি-পিন)।

## ৪. `context_tiers.py` — designed-not-wired (dead নয়)

- L0/L1/L2 governance-tier মডেল (#4051 Roadmap v2 §3.1, OpenViking-অনুপ্রাণিত): L0 = constitution context (সর্বদা loaded, drift-detect), L1 = task contract, L2 = retrieved experience।
- **Executable spec আছে**: `core/tests/memory/test_context_tiers.py` — L0 parse, hash-stability, drift-detect।
- **০ prod importer** — wiring আজ নেই, কিন্তু issue-র নিয়ম: zero-record/consumer ≠ dead code। Deprecate/delete নয়; runtime wiring = আলাদা acceptance। Contract-টেস্ট §৩ অবস্থা দৃশ্যমান রাখে — wire হলে ownership doc আপডেট বাধ্যতামূলক।

## ৫. পরের slice-এর দরজা

1. SSOT-adapter wiring completeness (সব write-path dual-write দিয়ে যায় কি না — runtime প্রমাণ)
2. zero-learning ফিক্স: UnifiedMemoryInterface ↔ ssot_adapter সংযোগ + Tower tool-গুলোর read-path
3. context_tiers runtime wiring (L2 ↔ episodic/chroma retrieval)
