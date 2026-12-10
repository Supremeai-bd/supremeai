from __future__ import annotations

try:
    from tools.knowledge.cards import ToolKnowledgeCard
except ImportError:
    from .cards import ToolKnowledgeCard

# বাংলা মন্তব্য: EVOLUTION ক্যাটাগরির কার্ড-ডেটা; মূল order index অক্ষত রাখা হয়েছে.


def _build_evolution_cards_1() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            24,
            ToolKnowledgeCard(
                tool_id="evolution.agent_breeder",
                tool_name="Evolution Engine — Agent Breeder (Genetic Algorithm)",
                category="EVOLUTION",
                file_path="backend/core/evolution/agent_breeder.py",
                intent_triggers=[
                    "breed agents",
                    "genetic algorithm",
                    "evolve agent",
                    "crossover agents",
                    "produce better agent",
                    "agent mutation",
                    "roulette selection",
                    "spawn superior offspring",
                    "agent genetics",
                    "llm crossover",
                ],
                cognitive_intents=["EVOLUTION"],
                description=(
                    "Performs genetic breeding of two parent agents to produce a superior offspring. "
                    "4-step process: (1) Selection via roulette-wheel or tournament from breeding pool, "
                    "(2) Crossover of JSONB chromosomes (uniform or single-point), "
                    "(3) Mutation via Gaussian perturbation + LLM-guided trait refinement, "
                    "(4) Evaluation via fitness scoring through shadow deployment. "
                    "Uses genetic algorithms to evolve agents beyond human-designed configurations."
                ),
                when_to_use="Run during EVOLUTION cycle when FitnessEngine reports 2+ agents with complementary strengths. Breeds a new candidate agent.",
                when_not_to_use="Do not run during active production traffic. Always test offspring in shadow deployment first.",
                inputs=[
                    "parent_a: AgentConfig",
                    "parent_b: AgentConfig",
                    "breeding_strategy: str (roulette|tournament)",
                ],
                outputs=[
                    "offspring_config: AgentConfig with bred traits",
                    "mutation_log",
                    "fitness_estimate",
                ],
                chain_before=["evolution.fitness_engine", "evolution.performance_oracle"],
                chain_after=["evolution.fitness_engine", "evolution.self_evolution_agent"],
                cli_example="from core.evolution.agent_breeder import AgentBreeder; AgentBreeder().breed(parent_a, parent_b)",
                confidence_weight=0.88,
                cost_tokens="low",
                requires_network=False,
                tags=[
                    "evolution",
                    "genetic-algorithm",
                    "breeding",
                    "crossover",
                    "mutation",
                    "self-evolution",
                ],
            ),
        ),
        (
            25,
            ToolKnowledgeCard(
                tool_id="evolution.auto_skill_creator",
                tool_name="Evolution Engine — Auto Skill Creator (Zero-Gap Pipeline)",
                category="EVOLUTION",
                file_path="backend/core/evolution/auto_skill_creator.py",
                intent_triggers=[
                    "auto create skill",
                    "generate new skill autonomously",
                    "skill generation",
                    "create capability automatically",
                    "autonomous skill synthesis",
                    "validate generated code",
                    "ast security scan new skill",
                    "ci dry run new skill",
                    "atomic skill registration",
                ],
                cognitive_intents=["EVOLUTION", "FEATURE_SYNTHESIS"],
                description=(
                    "Core of the SupremeAI self-evolution engine. Autonomously generates, validates, and "
                    "registers new skills. Pipeline: generate skill code via LLM -> AST security scan "
                    "-> CI/CD dry run -> atomic database transaction for registration. "
                    "Implements Zero-Gap pipeline to ensure only safe, validated code enters production. "
                    "Triggered when SelfEvolutionAgent identifies a missing capability."
                ),
                when_to_use="After SelfEvolutionAgent identifies a missing skill or after repeated task failures expose a capability gap.",
                when_not_to_use="Never call directly without governance_policy clearance. Always requires AST scan before any file write.",
                inputs=[
                    "skill_spec: dict (name, description, expected_inputs, expected_outputs)",
                    "context: str",
                ],
                outputs=["SkillDefinition: file_path, version, test_cases, security_scan_result"],
                chain_before=["shield.governance_policy", "evolution.self_evolution_agent"],
                chain_after=[
                    "evolution.fitness_engine",
                    "intelligence.skill_distiller",
                    "memory.ai_memory ingestion",
                ],
                cli_example="from core.evolution.auto_skill_creator import AutoSkillCreator; AutoSkillCreator().create(skill_spec)",
                confidence_weight=0.91,
                cost_tokens="low",
                requires_network=True,
                tags=[
                    "evolution",
                    "skill-creation",
                    "autonomous",
                    "ast-scan",
                    "zero-gap",
                    "self-evolution",
                ],
            ),
        ),
    ]


def _build_evolution_cards_2() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            26,
            ToolKnowledgeCard(
                tool_id="evolution.daily_learner",
                tool_name="Evolution Engine — Daily Learner (Self-Directed Learning Cycle)",
                category="EVOLUTION",
                file_path="backend/core/evolution/daily_learner.py",
                intent_triggers=[
                    "daily learning",
                    "scan arxiv",
                    "auto learn new techniques",
                    "self directed learning",
                    "goal decomposition",
                    "impact to effort",
                    "learn from github",
                    "integrate new discoveries",
                    "daily improvement",
                    "autonomous research",
                    "knowledge refresh daily",
                ],
                cognitive_intents=["EVOLUTION", "FEATURE_SYNTHESIS"],
                description=(
                    "Fully autonomous learning agent that runs daily: "
                    "(1) Auto-decomposes goals into executable sub-tasks, "
                    "(2) Scans ArXiv, GitHub, and internal knowledge base for new techniques, "
                    "(3) Self-prioritizes learning based on impact-to-effort ratio, "
                    "(4) Integrates discoveries into EvolutionEngine, "
                    "(5) Generates self-validation test suites for learned capabilities. "
                    "Zero-cost: uses heuristic scoring + free-tier LLM routing + cached results."
                ),
                when_to_use="Run daily (scheduled cron, midnight UTC). Also run after any Phase milestone to discover next-phase techniques.",
                when_not_to_use="Do not run more than once per day — results are cached. Not for immediate incident response.",
                inputs=["goals: list[str]", "knowledge_sources: list (arxiv|github|internal)"],
                outputs=["LearningPlan: prioritized sub-tasks, discovered techniques, test suites"],
                chain_before=[],
                chain_after=["evolution.evolution_engine", "memory.ai_memory ingestion"],
                cli_example="from core.evolution.daily_learner import DailyLearner; await DailyLearner().run_daily_cycle(goals=['improve rate limiting'])",
                confidence_weight=0.87,
                cost_tokens="zero",
                requires_network=True,
                tags=[
                    "learning",
                    "daily",
                    "arxiv",
                    "github",
                    "self-directed",
                    "goal-decomposition",
                    "cron",
                ],
            ),
        ),
        (
            27,
            ToolKnowledgeCard(
                tool_id="evolution.evolution_engine",
                tool_name="Evolution Engine — Core (Failure Pattern Detector & Improvement Hub)",
                category="EVOLUTION",
                file_path="backend/core/evolution/evolution_engine.py",
                intent_triggers=[
                    "record task outcome",
                    "detect failure pattern",
                    "propose skill improvement",
                    "optimize prompt",
                    "evolution engine core",
                    "task failure tracking",
                    "llm improvement proposal",
                    "supabase sqlite evolution",
                    "user feedback evolution",
                    "adapt system",
                ],
                cognitive_intents=["EVOLUTION", "REPAIR"],
                description=(
                    "Core evolutionary learning engine. Records task outcomes, detects repeated failure "
                    "patterns (underperforming prompts, repeated failures), and proposes improvements "
                    "via LLM interaction. Manages user feedback loop. "
                    "Dual storage: Supabase (production) + local SQLite (offline fallback). "
                    "The central hub that all other evolution modules report to and pull from."
                ),
                when_to_use="Invoked after every task completion to record outcome. Also query for failure patterns before proposing skill improvements.",
                when_not_to_use="Not for real-time request processing — background async only.",
                inputs=[
                    "task_id: str",
                    "outcome: dict (success/failure, latency, quality_score)",
                    "user_feedback: str (optional)",
                ],
                outputs=[
                    "EvolutionRecord stored in DB",
                    "ImprovementProposal (if pattern detected)",
                    "updated skill scores",
                ],
                chain_before=[],
                chain_after=[
                    "evolution.auto_skill_creator",
                    "evolution.agent_breeder",
                    "memory.ai_memory ingestion",
                ],
                cli_example="from core.evolution.evolution_engine import EvolutionEngine; await EvolutionEngine().record_outcome(task_id, outcome)",
                confidence_weight=0.93,
                cost_tokens="zero",
                requires_network=False,
                tags=[
                    "evolution",
                    "pattern-detection",
                    "feedback-loop",
                    "sqlite",
                    "supabase",
                    "core",
                ],
            ),
        ),
    ]


def _build_evolution_cards_3() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            28,
            ToolKnowledgeCard(
                tool_id="evolution.fitness_engine",
                tool_name="Evolution Engine — Fitness Engine (Skill Lifecycle Manager)",
                category="EVOLUTION",
                file_path="backend/core/evolution/fitness_engine.py",
                intent_triggers=[
                    "fitness score",
                    "skill performance",
                    "deprecate skill",
                    "prune skill",
                    "skill lifecycle",
                    "underperforming skill",
                    "skill quality control",
                    "soft prune",
                    "skill registry fitness",
                    "automated fitness",
                ],
                cognitive_intents=["EVOLUTION", "AUDIT_RADAR"],
                description=(
                    "Manages fitness evaluation and lifecycle of dynamic AI skills. "
                    "Tracks skill execution metrics, calculates composite performance scores, "
                    "and automatically deprecates or soft-prunes underperforming skills. "
                    "Phase 3: AutomatedFitnessEngine with precision scoring and zero fake fallbacks. "
                    "Integrates with skill registries, databases, and filesystem."
                ),
                when_to_use="Run continuously as background process after every skill execution. Run before breeding and before evolution proposals to get current fitness scores.",
                when_not_to_use="Not a real-time tool — scores accumulate over many executions before pruning decisions.",
                inputs=[
                    "skill_id: str",
                    "execution_metrics: dict (latency, success_rate, quality)",
                ],
                outputs=[
                    "FitnessScore: composite score",
                    "LifecycleDecision: KEEP|IMPROVE|DEPRECATE|PRUNE",
                ],
                chain_before=["evolution.evolution_engine"],
                chain_after=["evolution.agent_breeder", "evolution.self_evolution_agent"],
                cli_example="from core.evolution.fitness_engine import FitnessEngine; FitnessEngine().score_skill(skill_id, metrics)",
                confidence_weight=0.92,
                cost_tokens="zero",
                requires_network=False,
                tags=[
                    "fitness",
                    "skill-lifecycle",
                    "deprecation",
                    "pruning",
                    "quality-control",
                    "evolution",
                ],
            ),
        ),
        (
            29,
            ToolKnowledgeCard(
                tool_id="evolution.performance_oracle",
                tool_name="Evolution Engine — Performance Oracle (Agent Weakness Identifier)",
                category="EVOLUTION",
                file_path="backend/core/evolution/performance_oracle.py",
                intent_triggers=[
                    "track agent performance",
                    "weakest link agent",
                    "retrain agent",
                    "replace agent",
                    "deprecate agent",
                    "composite agent score",
                    "response time tracking",
                    "accuracy tracking",
                    "cost tracking",
                    "performance oracle",
                    "agent weakness identification",
                ],
                cognitive_intents=["EVOLUTION", "AUDIT_RADAR"],
                description=(
                    "Tracks agent performance (response time, accuracy, cost), identifies weakest links, "
                    "and suggests: Retrain / Replace / Deprecate / Optimize / Breed new agent. "
                    "Uses configurable weights for composite scoring — all thresholds from settings, not hardcoded. "
                    "Feeds recommendations to AgentBreeder and SelfEvolutionAgent."
                ),
                when_to_use="Run on scheduled interval (every 6h) to score all active agents. Run before any breeding or replacement decision.",
                when_not_to_use="Not for real-time per-request decisions — use model_router_economist for that.",
                inputs=["agent_id: str", "metrics_window: int (hours, default 24)"],
                outputs=["PerformanceReport: scores per agent, weakest_links, recommended_actions"],
                chain_before=[],
                chain_after=["evolution.agent_breeder", "evolution.self_evolution_agent"],
                cli_example="from core.evolution.performance_oracle import PerformanceOracle; PerformanceOracle().identify_weakest_links(window_hours=24)",
                confidence_weight=0.90,
                cost_tokens="zero",
                requires_network=False,
                tags=[
                    "performance",
                    "oracle",
                    "weakness-detection",
                    "retrain",
                    "replace",
                    "evolution",
                ],
            ),
        ),
    ]


def _build_evolution_cards_4() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            30,
            ToolKnowledgeCard(
                tool_id="evolution.self_evolution_agent",
                tool_name="Evolution Engine — Self Evolution Agent (Autonomous Improvement Daemon)",
                category="EVOLUTION",
                file_path="backend/core/evolution/self_evolution_agent.py",
                intent_triggers=[
                    "self evolution",
                    "continuous evolution loop",
                    "monitor skill fitness",
                    "trigger skill refactor",
                    "generate new capabilities",
                    "zero gap pipeline",
                    "ast security scan evolution",
                    "autonomous self improve",
                    "evolution loop daemon",
                ],
                cognitive_intents=["EVOLUTION"],
                description=(
                    "Autonomous continuous loop that monitors skill fitness and drives self-improvement. "
                    "Evaluates all skill fitness scores -> identifies below-threshold skills "
                    "-> initiates refactoring OR generates new skills to fill gaps. "
                    "Zero-Gap pipeline ensures safe integration: AST scan -> CI/CD dry run -> atomic DB transaction. "
                    "Runs as a background daemon in FastAPI lifespan."
                ),
                when_to_use="Deploy as background daemon alongside the backend. Also call directly to trigger an immediate evolution cycle.",
                when_not_to_use="Do not call in a request-response context. Background-only.",
                inputs=["fitness_threshold: float (default 0.7)", "cycle_interval: int (seconds)"],
                outputs=[
                    "EvolutionCycleReport: skills_improved, skills_created, skills_deprecated"
                ],
                chain_before=["evolution.fitness_engine", "evolution.performance_oracle"],
                chain_after=["evolution.auto_skill_creator", "evolution.agent_breeder"],
                cli_example="from core.evolution.self_evolution_agent import SelfEvolutionAgent; await SelfEvolutionAgent().run_evolution_cycle()",
                confidence_weight=0.91,
                cost_tokens="low",
                requires_network=True,
                tags=[
                    "self-evolution",
                    "continuous",
                    "daemon",
                    "zero-gap",
                    "ast-scan",
                    "autonomous",
                ],
            ),
        ),
        (
            31,
            ToolKnowledgeCard(
                tool_id="evolution.self_updater",
                tool_name="Evolution Engine — Self Updater (Runtime Multi-File Patch Engine)",
                category="EVOLUTION",
                file_path="backend/core/evolution/self_updater.py",
                intent_triggers=[
                    "apply runtime patch",
                    "self update code",
                    "multi file patch",
                    "self healing rollback",
                    "code update runtime",
                    "apply diff runtime",
                    "automated code patch",
                    "rollback patch",
                ],
                cognitive_intents=["EVOLUTION", "REPAIR"],
                description=(
                    "Secure mechanism for applying runtime code updates and multi-file patches. "
                    "All write operations restricted to ALLOWED_BASE_DIR (cannot escape repo root). "
                    "Supports atomic multi-file patch application with automatic rollback on failure. "
                    "Self-healing: if a patch causes failures, auto-reverts to previous state."
                ),
                when_to_use="Final step of EVOLUTION pipeline after governance_policy, artifact_integrity, and canary all pass. Applies the verified patch to production code.",
                when_not_to_use="NEVER call without prior governance_policy clearance and artifact_integrity verification.",
                inputs=[
                    "patch: dict (file_path, content, backup_path)",
                    "authorized: bool (must be True)",
                ],
                outputs=["PatchResult: applied_files, backup_paths, rollback_available"],
                chain_before=["shield.governance_policy", "shield.artifact_integrity"],
                chain_after=["evolution.fitness_engine"],
                cli_example="from core.evolution.self_updater import SelfUpdater; SelfUpdater(authorized=True).apply_patch(patch)",
                confidence_weight=0.95,
                cost_tokens="zero",
                requires_network=False,
                tags=["self-updater", "patch", "runtime", "rollback", "atomic", "evolution"],
            ),
        ),
    ]


def _build_evolution_cards_5() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            32,
            ToolKnowledgeCard(
                tool_id="evolution.skill_graph",
                tool_name="Evolution Engine — Skill Graph (Semantic Skill DAG Router)",
                category="EVOLUTION",
                file_path="backend/core/evolution/skill_graph.py",
                intent_triggers=[
                    "skill graph",
                    "skill dependencies",
                    "semantic skill map",
                    "skill routing",
                    "fallback skill routing",
                    "skill compatibility",
                    "dynamic skill weights",
                    "skill dag",
                    "input output type matching",
                ],
                cognitive_intents=["EVOLUTION", "FEATURE_SYNTHESIS"],
                description=(
                    "Dynamic directed graph (DAG) representation of all skills using networkx. "
                    "Features: input-output type compatibility verification, dynamic weights, "
                    "and fallback routing when primary skill is unavailable. "
                    "Enables finding alternative skill paths when one skill fails. "
                    "Used by master_orchestrator and skill_manager for routing decisions."
                ),
                when_to_use="Query before any skill invocation to verify compatibility and find fallback paths. Updated automatically when skills are added/deprecated.",
                when_not_to_use="Not a standalone CLI tool — library module used by orchestrators.",
                inputs=["skill_id: str", "input_types: list", "output_types: list"],
                outputs=[
                    "CompatiblePath: list of skills",
                    "FallbackRoute: alternative path if primary unavailable",
                ],
                chain_before=[],
                chain_after=[
                    "orchestrator.master_cognitive_orchestrator",
                    "evolution.fitness_engine",
                ],
                cli_example="from core.evolution.skill_graph import EvolutionSkillGraph; path = EvolutionSkillGraph().find_path(from_skill, to_skill)",
                confidence_weight=0.89,
                cost_tokens="zero",
                requires_network=False,
                tags=["skill-graph", "dag", "routing", "fallback", "networkx", "compatibility"],
            ),
        ),
    ]


def build_evolution_cards() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        *_build_evolution_cards_1(),
        *_build_evolution_cards_2(),
        *_build_evolution_cards_3(),
        *_build_evolution_cards_4(),
        *_build_evolution_cards_5(),
    ]
