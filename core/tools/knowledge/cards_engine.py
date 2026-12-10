from __future__ import annotations

try:
    from tools.knowledge.cards import ToolKnowledgeCard
except ImportError:
    from .cards import ToolKnowledgeCard

# বাংলা মন্তব্য: ENGINE ক্যাটাগরির কার্ড-ডেটা; মূল order index অক্ষত রাখা হয়েছে.


def _build_engine_cards_1() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            6,
            ToolKnowledgeCard(
                tool_id="engine.discovery_fabric.source_scout",
                tool_name="Discovery Fabric — Source Scout",
                category="ENGINE",
                file_path="tools/discovery_fabric/supremeai_discovery/source_scout.py",
                intent_triggers=[
                    "find open source solution",
                    "search github",
                    "find library",
                    "discover package",
                    "best python package for",
                    "search npm",
                    "huggingface model",
                    "pypi search",
                    "what tool exists for",
                    "open source alternative",
                ],
                cognitive_intents=["REPAIR", "FEATURE_SYNTHESIS"],
                description="Searches GitHub, npm, PyPI, and HuggingFace for the best existing open-source solutions matching a query. Scores each candidate by trust (0.82 for GitHub), freshness, relevance, maturity, and license safety. Returns ranked candidates with MIT/Apache license filtering.",
                when_to_use="After gap_finder or incident_replay identifies a problem, use source_scout to find if an existing open-source solution already exists before building from scratch.",
                when_not_to_use="Do not use if ai_memory already contains a verified solution for this exact problem (query memory first).",
                inputs=["query: str", "limit_per_source: int (default 8)"],
                outputs=[
                    "candidates: list[Candidate] with trust, score, license, stars, freshness"
                ],
                chain_before=["radar.gap_miner.incident_replay", "radar.gap_finder"],
                chain_after=["knowledge_os.knowledge_quarantine", "engine.knowledge_squeezer"],
                cli_example='python tools/discovery_fabric/supremeai_discovery/source_scout.py "asyncio timeout retry python" --limit 5',
                confidence_weight=0.88,
                cost_tokens="zero",
                requires_network=True,
                tags=["discovery", "open-source", "github", "pypi", "npm", "huggingface"],
            ),
        ),
        (
            7,
            ToolKnowledgeCard(
                tool_id="engine.discovery_fabric.trust_engine",
                tool_name="Discovery Fabric — Trust Engine",
                category="ENGINE",
                file_path="tools/discovery_fabric/supremeai_discovery/trust_engine.py",
                intent_triggers=[
                    "verify source trustworthiness",
                    "score evidence quality",
                    "how reliable is this",
                    "authority score",
                    "freshness check",
                    "reproducibility",
                    "conflict scoring",
                ],
                cognitive_intents=["REPAIR", "FEATURE_SYNTHESIS", "AUDIT_RADAR"],
                description="Scores discovered candidates on evidence quality, source authority, freshness, reproducibility, and conflict risk. Prevents low-quality or malicious sources from being adopted.",
                when_to_use="Always run after source_scout and before knowledge_quarantine.",
                when_not_to_use="Not a standalone tool — always part of the discovery pipeline.",
                inputs=["candidates: list[Candidate]", "prefer_open_source: bool"],
                outputs=["ranked candidates with composite trust scores"],
                chain_before=["engine.discovery_fabric.source_scout"],
                chain_after=["knowledge_os.knowledge_quarantine"],
                cli_example="from supremeai_discovery.trust_engine import TrustEngine; TrustEngine().score(candidates)",
                confidence_weight=0.91,
                cost_tokens="zero",
                requires_network=False,
                tags=["trust", "scoring", "security", "offline"],
            ),
        ),
    ]


def _build_engine_cards_2() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            8,
            ToolKnowledgeCard(
                tool_id="engine.solution_synthesizer",
                tool_name="Solution Synthesizer — Autonomous Patch Engine",
                category="ENGINE",
                file_path="tools/solution_synthesizer/tools/solution_synthesizer.py",
                intent_triggers=[
                    "apply fix",
                    "generate patch",
                    "synthesize solution",
                    "repair code",
                    "auto fix",
                    "create patch file",
                    "sandbox test fix",
                    "apply diff",
                ],
                cognitive_intents=["REPAIR"],
                description="Takes a structured issue/gap report, gathers code context, requests a minimal structured patch from the AI solver endpoint (OpenAI-compatible), validates the patch in an isolated sandbox copy, runs tests, and only then optionally applies the verified patch with timestamped backup. Dry-run by default — requires --apply flag for real changes.",
                when_to_use="Final step in the REPAIR pipeline after discovery and governance validation. Only apply on allowlisted targets.",
                when_not_to_use="Never use on protected files (core/security/, billing/, api/dependencies.py).",
                inputs=[
                    "project_root: str",
                    "issue: dict (gap-report entry or issue.json)",
                    "--apply flag",
                ],
                outputs=[
                    "solution_synthesizer.json report",
                    "verified .patch file (optional)",
                    ".supremeai_backups/ backup",
                ],
                chain_before=[
                    "shield.governance_policy",
                    "engine.discovery_fabric.source_scout",
                    "knowledge_os.knowledge_quarantine",
                ],
                chain_after=["evolution.canary_manager", "memory.ai_memory ingestion"],
                cli_example="python tools/solution_synthesizer/tools/solution_synthesizer.py . --issue reports/gap-report.json\npython tools/solution_synthesizer/tools/solution_synthesizer.py . --issue reports/gap-report.json --apply",
                confidence_weight=0.96,
                cost_tokens="low",
                requires_network=True,
                tags=["repair", "patch", "sandbox", "auto-fix", "safety"],
            ),
        ),
        (
            9,
            ToolKnowledgeCard(
                tool_id="engine.knowledge_squeezer",
                tool_name="Knowledge Squeezer — Multi-Model Adversarial Distillation",
                category="ENGINE",
                file_path="tools/knowledge_squeezer/knowledge_squeezer/engine.py",
                intent_triggers=[
                    "squeeze knowledge",
                    "multi model debate",
                    "adversarial audit",
                    "socratic questioning",
                    "best architecture for",
                    "deep synthesis",
                    "first principles",
                    "distill knowledge",
                    "what is the best way to",
                    "expert consensus",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS"],
                description="7-stage multi-model knowledge distillation engine: (1) Independent generation, (2) Cross-model adversarial audit, (3) Socratic gap mining, (4) First-principles reconstruction, (5) Structured synthesis, (6) Confidence/scoring gate, (7) Optional promotion to ai_memory. Requires at least one of DEEPSEEK_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY.",
                when_to_use="For deep architectural decisions, complex problem solving, or when multiple AI models' perspectives are needed. Central engine of FEATURE_SYNTHESIS pipeline.",
                when_not_to_use="Do not call for simple bug fixes — use solution_synthesizer. Requires API keys and token budget.",
                inputs=["topic: str", "providers: list (deepseek/claude/gemini)"],
                outputs=[
                    "distilled_knowledge_artifact.json with principles, confidence, multi-model_consensus"
                ],
                chain_before=["radar.gap_miner.project_fingerprint"],
                chain_after=[
                    "knowledge_os.truth_hierarchy",
                    "intelligence_extensions.skill_distiller",
                    "memory.ai_memory ingestion",
                ],
                cli_example='python tools/knowledge_squeezer/scripts/knowledge_squeezer.py "How to build a zero-cost distributed rate limiter?"',
                confidence_weight=0.94,
                cost_tokens="medium",
                requires_network=True,
                tags=["knowledge", "multi-model", "adversarial", "synthesis", "distillation"],
            ),
        ),
    ]


def _build_engine_cards_3() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            13,
            ToolKnowledgeCard(
                tool_id="intelligence.skill_distiller",
                tool_name="Intelligence Extensions — Skill Distiller",
                category="ENGINE",
                file_path="tools/intelligence_extensions/supremeai_intelligence/skill_distiller.py",
                intent_triggers=[
                    "create new skill",
                    "distill workflow",
                    "automate repeated task",
                    "convert workflow to skill",
                    "build reusable tool",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS", "EVOLUTION"],
                description="Converts repeated successful workflows into reusable, versioned skills with tests. When the same pattern of tool calls succeeds 3+ times, distiller extracts it into a permanent skill.",
                when_to_use="At the end of FEATURE_SYNTHESIS pipeline, after truth_hierarchy confirms the knowledge.",
                when_not_to_use="Not for one-off repairs.",
                inputs=["workflow_trace: list[dict]", "success_count: int"],
                outputs=["SkillDefinition: name, version, schema, test_cases"],
                chain_before=["knowledge_os.truth_hierarchy"],
                chain_after=[
                    "backend.core.evolution.auto_skill_creator",
                    "memory.ai_memory ingestion",
                ],
                cli_example="from supremeai_intelligence.skill_distiller import SkillDistiller; SkillDistiller().distill(workflow_trace)",
                confidence_weight=0.91,
                cost_tokens="zero",
                requires_network=False,
                tags=["skill", "automation", "distillation", "offline"],
            ),
        ),
        (
            14,
            ToolKnowledgeCard(
                tool_id="intelligence.model_router_economist",
                tool_name="Intelligence Extensions — Model Router Economist",
                category="ENGINE",
                file_path="tools/intelligence_extensions/supremeai_intelligence/model_router_economist.py",
                intent_triggers=[
                    "choose best model",
                    "cost-aware routing",
                    "which ai model",
                    "budget routing",
                    "model selection",
                    "cheapest model for task",
                    "zero cost ai",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS", "REPAIR"],
                description="Selects the optimal AI model for each subtask based on complexity, expected value, latency, historical accuracy per domain, and token budget. Prevents expensive models from being called for simple tasks.",
                when_to_use="Always before any LLM API call in the knowledge_squeezer or solution_synthesizer.",
                when_not_to_use="Not for offline/static analysis tasks.",
                inputs=["task: dict", "budget_tokens: int", "available_providers: list"],
                outputs=["ModelRoutingDecision: model, provider, estimated_cost, rationale"],
                chain_before=[],
                chain_after=["engine.knowledge_squeezer", "engine.solution_synthesizer"],
                cli_example="from supremeai_intelligence.model_router_economist import ModelRouterEconomist; ModelRouterEconomist().route(task)",
                confidence_weight=0.89,
                cost_tokens="zero",
                requires_network=False,
                tags=["routing", "budget", "optimization", "zero-cost-overhead"],
            ),
        ),
    ]


def _build_engine_cards_4() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            17,
            ToolKnowledgeCard(
                tool_id="autonomy.self_heal_loop",
                tool_name="Autonomy Pack — Self-Heal Loop",
                category="ENGINE",
                file_path="tools/autonomy/tools/self_heal_loop.py",
                intent_triggers=[
                    "continuous healing",
                    "watch for errors",
                    "daemon repair",
                    "auto-monitor",
                    "always-on healing",
                    "background repair",
                ],
                cognitive_intents=["REPAIR"],
                description="Long-running background watchdog that monitors logs/health endpoints and triggers the self-healing pipeline whenever degradation is detected. Intended as a sidecar process.",
                when_to_use="Deploy as background daemon alongside the SupremeAI backend in production.",
                when_not_to_use="Not for one-shot repairs — use master_orchestrator --intent repair directly.",
                inputs=["watch_path: str", "poll_interval: int (seconds)"],
                outputs=["Continuous monitoring with triggered repair pipelines"],
                chain_before=[],
                chain_after=["orchestrator.master_cognitive_orchestrator"],
                cli_example="python tools/autonomy/self_heal_loop.py --watch logs/ --interval 60",
                confidence_weight=0.90,
                cost_tokens="zero",
                requires_network=False,
                tags=["autonomy", "daemon", "watchdog", "self-healing"],
            ),
        ),
        (
            37,
            ToolKnowledgeCard(
                tool_id="autonomy.agent_change_budget",
                tool_name="Autonomy — Agent Change Budget (Risk Level Classifier)",
                category="ENGINE",
                file_path="tools/autonomy/tools/agent_change_budget.py",
                intent_triggers=[
                    "change budget",
                    "risk classify change",
                    "how risky is this change",
                    "change impact assessment",
                    "low medium high critical change",
                    "safe to automate change",
                    "change risk level",
                ],
                cognitive_intents=["EVOLUTION", "REPAIR"],
                description=(
                    "Risk classifier for proposed code changes. Scores changes as LOW/MEDIUM/HIGH/CRITICAL "
                    "based on: number of files changed, external dependencies, data migration, "
                    "auth/security changes, production scope. "
                    "Prevents agents from making overly risky changes autonomously."
                ),
                when_to_use="Always run BEFORE any automated code change. If CRITICAL -> require human approval before proceeding.",
                when_not_to_use="Not for runtime request handling.",
                inputs=[
                    "--files list",
                    "--external (flag)",
                    "--data-migration (flag)",
                    "--auth (flag)",
                    "--production (flag)",
                ],
                outputs=["change_budget.json: {score, level: LOW|MEDIUM|HIGH|CRITICAL}"],
                chain_before=[],
                chain_after=["shield.governance_policy", "engine.solution_synthesizer"],
                cli_example="python tools/autonomy/tools/agent_change_budget.py --files a.py b.py --production --output reports/change_budget.json",
                confidence_weight=0.95,
                cost_tokens="zero",
                requires_network=False,
                tags=["change-budget", "risk", "classifier", "safety", "autonomous", "offline"],
            ),
        ),
    ]


def _build_engine_cards_5() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            38,
            ToolKnowledgeCard(
                tool_id="autonomy.autonomy_cycle",
                tool_name="Autonomy — Autonomy Cycle (Observe-Diagnose-Plan-Verify Loop)",
                category="ENGINE",
                file_path="tools/autonomy/tools/autonomy_cycle.py",
                intent_triggers=[
                    "autonomy cycle",
                    "observe diagnose plan verify",
                    "full autonomy loop",
                    "run all autonomy tools",
                    "autonomous improvement cycle",
                    "complete local self-improvement",
                ],
                cognitive_intents=["EVOLUTION", "AUDIT_RADAR"],
                description=(
                    "Orchestrates the full autonomy cycle: Observe -> Diagnose -> Plan -> Verify. "
                    "Runs in sequence: maintenance_watchdog -> deploy_guard -> capability_builder. "
                    "Single command to run the complete local autonomy loop "
                    "without touching the production backend."
                ),
                when_to_use="Run weekly or after major feature additions as a local autonomy health check. Best entry point for the full offline autonomy pipeline.",
                when_not_to_use="Not for production — local offline tool only.",
                inputs=["project: str (project root path)", "--output: str"],
                outputs=["autonomy_cycle.json: combined results from all 3 steps"],
                chain_before=[],
                chain_after=[
                    "autonomy.maintenance_watchdog",
                    "autonomy.deploy_guard",
                    "autonomy.capability_builder",
                ],
                cli_example="python tools/autonomy/tools/autonomy_cycle.py . --output reports/autonomy_cycle.json",
                confidence_weight=0.90,
                cost_tokens="zero",
                requires_network=False,
                tags=[
                    "autonomy",
                    "cycle",
                    "observe",
                    "diagnose",
                    "plan",
                    "verify",
                    "loop",
                    "offline",
                ],
            ),
        ),
        (
            39,
            ToolKnowledgeCard(
                tool_id="autonomy.capability_builder",
                tool_name="Autonomy — Capability Builder (Project Capability Gap Mapper)",
                category="ENGINE",
                file_path="tools/autonomy/tools/capability_builder.py",
                intent_triggers=[
                    "map project capabilities",
                    "what can this project do",
                    "capability gap analysis",
                    "missing capability",
                    "project domain analysis",
                    "what needs to be built",
                    "existing vs needed capability",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS", "AUDIT_RADAR"],
                description=(
                    "Analyzes a project codebase to map existing capabilities and identify gaps "
                    "relative to a stated goal. Domains: web_app, api, data, ai, devops, automation. "
                    "Keyword matching against file names classifies current capabilities. "
                    "Outputs a capability plan showing what exists and what is missing for the goal."
                ),
                when_to_use="Run when starting a new feature to understand what already exists and what needs building. Part of the autonomy_cycle.",
                when_not_to_use="Not for runtime decisions.",
                inputs=["project: str (project root)", "--goal: str (what you want to build)"],
                outputs=[
                    "capability_plan.json: {existing_capabilities, missing_for_goal, recommendations}"
                ],
                chain_before=["autonomy.autonomy_cycle"],
                chain_after=["engine.solution_synthesizer"],
                cli_example="python tools/autonomy/tools/capability_builder.py . --goal 'build real-time rate limiter' --output reports/capability_plan.json",
                confidence_weight=0.85,
                cost_tokens="zero",
                requires_network=False,
                tags=["capability", "mapping", "gap-analysis", "domain", "offline"],
            ),
        ),
    ]


def _build_engine_cards_6() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            42,
            ToolKnowledgeCard(
                tool_id="autonomy.source_trust_engine",
                tool_name="Autonomy — Source Trust Engine (Offline Evidence Quality Scorer)",
                category="ENGINE",
                file_path="tools/autonomy/tools/source_trust_engine.py",
                intent_triggers=[
                    "score knowledge sources",
                    "source trust score",
                    "evidence quality ranking",
                    "accept reject source",
                    "authority freshness provenance scoring",
                    "offline source reliability check",
                ],
                cognitive_intents=["REPAIR", "FEATURE_SYNTHESIS"],
                description=(
                    "Scores a list of knowledge sources on 5 dimensions: "
                    "authority (35%), freshness (20%), provenance (20%), corroboration (15%), conflicts (-25%). "
                    "Decision gate: trust_score >= 75 AND conflicts < 0.2 -> ACCEPT; >= 50 -> REVIEW; else REJECT. "
                    "Offline CLI version (different from discovery_fabric trust_engine)."
                ),
                when_to_use="Run after collecting raw sources before quarantine. Scores and ranks sources for ai_memory admission.",
                when_not_to_use="Not for real-time request handling — batch offline tool.",
                inputs=["--input: str (JSON file with sources list)"],
                outputs=[
                    "source_trust.json: {sources with trust_score and decision: accept|review|reject}"
                ],
                chain_before=["autonomy.knowledge_ingestor"],
                chain_after=["knowledge_os.knowledge_quarantine"],
                cli_example="python tools/autonomy/tools/source_trust_engine.py --input reports/sources.json --output reports/source_trust.json",
                confidence_weight=0.91,
                cost_tokens="zero",
                requires_network=False,
                tags=["trust", "scoring", "evidence", "offline", "source-quality"],
            ),
        ),
        (
            43,
            ToolKnowledgeCard(
                tool_id="autonomy.test_synthesizer",
                tool_name="Autonomy — Test Synthesizer (Failure-Driven Test Case Generator)",
                category="ENGINE",
                file_path="tools/autonomy/tools/test_synthesizer.py",
                intent_triggers=[
                    "generate tests from failure log",
                    "auto test generation",
                    "synthesize test cases from ci",
                    "regression test from error",
                    "test from failure log",
                    "auto create regression tests",
                ],
                cognitive_intents=["REPAIR", "EVOLUTION"],
                description=(
                    "Generates test case suggestions from CI/error logs. "
                    "Parses logs for: AssertionError, Traceback, FAILED, HTTP status, timeout patterns. "
                    "For each clue, generates appropriate test template: "
                    "API regression test, timeout regression test, assertion test. "
                    "Does NOT write tests automatically — outputs suggestions for human review."
                ),
                when_to_use="Run after any CI failure or incident to generate test suggestions that would catch the same failure next time.",
                when_not_to_use="Not for writing production test code directly — review suggestions first.",
                inputs=["--log: str (path to CI/error log file)"],
                outputs=["test_suggestions.json: {test_cases with kind, body, rationale}"],
                chain_before=["radar.gap_miner.incident_replay"],
                chain_after=["evolution.auto_skill_creator"],
                cli_example="python tools/autonomy/tools/test_synthesizer.py --log logs/ci_failure.txt --output reports/test_suggestions.json",
                confidence_weight=0.83,
                cost_tokens="zero",
                requires_network=False,
                tags=["test-synthesis", "auto-test", "regression", "ci-failure", "offline"],
            ),
        ),
    ]


def _build_engine_cards_7() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            45,
            ToolKnowledgeCard(
                tool_id="intelligence.contradiction_hunter",
                tool_name="Intelligence — Contradiction Hunter (Knowledge Conflict Detector)",
                category="ENGINE",
                file_path="tools/intelligence_extensions/supremeai_intelligence/contradiction_hunter.py",
                intent_triggers=[
                    "find contradictions in knowledge",
                    "knowledge conflicts",
                    "conflicting information",
                    "inconsistent facts",
                    "contradiction detection",
                    "conflicting claims",
                ],
                cognitive_intents=["AUDIT_RADAR", "FEATURE_SYNTHESIS"],
                description=(
                    "Finds contradictions and conflicts within the knowledge base. "
                    "Compares knowledge items for logical inconsistencies, conflicting facts, "
                    "or mutually exclusive claims. "
                    "Used in knowledge_squeezer Stage 2 (adversarial audit) to surface conflicts "
                    "between AI models outputs before synthesis."
                ),
                when_to_use="Run during knowledge_squeezer Stage 2 to identify model disagreements. Also run before injecting new knowledge that might contradict existing memory.",
                when_not_to_use="Not for code analysis — for knowledge/text content only.",
                inputs=["knowledge_items: list[dict]"],
                outputs=["ConflictReport: {contradictions, severity, recommended_resolution}"],
                chain_before=["engine.knowledge_squeezer"],
                chain_after=["knowledge_os.truth_hierarchy"],
                cli_example="from supremeai_intelligence.contradiction_hunter import ContradictionHunter; ContradictionHunter().find(knowledge_items)",
                confidence_weight=0.87,
                cost_tokens="zero",
                requires_network=False,
                tags=["contradiction", "conflict", "knowledge-quality", "offline"],
            ),
        ),
        (
            47,
            ToolKnowledgeCard(
                tool_id="intelligence.knowledge_graph_builder",
                tool_name="Intelligence — Knowledge Graph Builder (Fact Relationship Network)",
                category="ENGINE",
                file_path="tools/intelligence_extensions/supremeai_intelligence/knowledge_graph_builder.py",
                intent_triggers=[
                    "build knowledge graph",
                    "semantic graph facts",
                    "fact relationships",
                    "entity relationships knowledge",
                    "knowledge map",
                    "connect facts",
                    "knowledge network",
                    "graph enhanced retrieval",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS", "AUDIT_RADAR"],
                description=(
                    "Builds a semantic graph connecting knowledge items by relationships. "
                    "Nodes: knowledge items (facts, tools, skills). "
                    "Edges: relationships (supports, contradicts, extends, requires). "
                    "Enables graph traversal queries: 'What does X depend on?' / 'What contradicts Y?' "
                    "Enhances retrieval accuracy beyond pure vector similarity."
                ),
                when_to_use="Build/update graph after every knowledge injection batch. Query for enhanced retrieval during synthesis tasks.",
                when_not_to_use="Not for real-time per-request lookups — precomputed graph only.",
                inputs=["knowledge_items: list[dict]"],
                outputs=["KnowledgeGraph: nodes, edges, adjacency_map"],
                chain_before=["knowledge_os.truth_hierarchy"],
                chain_after=["memory.ai_memory ingestion"],
                cli_example="from supremeai_intelligence.knowledge_graph_builder import KnowledgeGraphBuilder; KnowledgeGraphBuilder().build(knowledge_items)",
                confidence_weight=0.85,
                cost_tokens="zero",
                requires_network=False,
                tags=["knowledge-graph", "semantic", "relationships", "graph", "retrieval"],
            ),
        ),
    ]


def _build_engine_cards_8() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            51,
            ToolKnowledgeCard(
                tool_id="radar.gap_miner.prompt_distiller",
                tool_name="Gap Miner — Prompt Distiller (Prompt Deduplication Compressor)",
                category="ENGINE",
                file_path="tools/gap_miner/tools/prompt_distiller.py",
                intent_triggers=[
                    "distill prompts",
                    "compress prompt file",
                    "deduplicate prompt blocks",
                    "remove duplicate prompt boilerplate",
                    "prompt optimization",
                    "prompt compression token reduction",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS"],
                description=(
                    "Compresses repetitive AI prompt/template files while preserving explicit constraints. "
                    "Identifies duplicate prompt blocks via normalized SHA-1 signature matching. "
                    "Safety: NEVER collapses blocks containing: must, never, always, required, security, constraint, format. "
                    "Reduces prompt token usage without losing critical instructions."
                ),
                when_to_use="Run on prompt template files that have grown large with repeated boilerplate. Reduces token costs for system prompts.",
                when_not_to_use="Do not run on prompts with unique context or dynamic content.",
                inputs=[
                    "input: str (path to prompt file)",
                    "--out: str (default reports/prompt-distilled.txt)",
                ],
                outputs=["prompt-distilled.txt: deduplicated prompt; reports blocks removed count"],
                chain_before=[],
                chain_after=["engine.knowledge_squeezer"],
                cli_example="python tools/gap_miner/tools/prompt_distiller.py prompts/system_prompt.txt --out reports/prompt-distilled.txt",
                confidence_weight=0.85,
                cost_tokens="zero",
                requires_network=False,
                tags=[
                    "prompt",
                    "distiller",
                    "compression",
                    "deduplication",
                    "token-optimization",
                    "offline",
                ],
            ),
        ),
    ]


def build_engine_cards() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        *_build_engine_cards_1(),
        *_build_engine_cards_2(),
        *_build_engine_cards_3(),
        *_build_engine_cards_4(),
        *_build_engine_cards_5(),
        *_build_engine_cards_6(),
        *_build_engine_cards_7(),
        *_build_engine_cards_8(),
    ]
