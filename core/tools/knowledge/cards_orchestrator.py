from __future__ import annotations

try:
    from tools.knowledge.cards import ToolKnowledgeCard
except ImportError:
    from .cards import ToolKnowledgeCard

# বাংলা মন্তব্য: ORCHESTRATOR ক্যাটাগরির কার্ড-ডেটা; মূল order index অক্ষত রাখা হয়েছে.


def _build_orchestrator_cards_1() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            16,
            ToolKnowledgeCard(
                tool_id="orchestrator.master_cognitive_orchestrator",
                tool_name="Master Cognitive Orchestrator — Central Control Plane",
                category="ORCHESTRATOR",
                file_path="backend/core/orchestration/master_cognitive_orchestrator.py",
                intent_triggers=[
                    "orchestrate pipeline",
                    "dispatch intent",
                    "run full pipeline",
                    "self heal",
                    "deep synthesis",
                    "run audit",
                    "governed evolution",
                    "autonomous repair",
                ],
                cognitive_intents=["REPAIR", "FEATURE_SYNTHESIS", "AUDIT_RADAR", "EVOLUTION"],
                description="The central metacognitive brain that routes to correct multi-tool pipeline chains based on CognitiveIntent. Dynamically merges tools: REPAIR=incident_replay+discovery+quarantine+synthesizer+governance, SYNTHESIS=dna+squeezer+truth+distiller+memory, AUDIT=gap_finder+drift+revaluation, EVOLUTION=proposal+governance+benchmark+canary.",
                when_to_use="This is the primary entry point for all autonomous cognitive tasks. Prefer this over calling individual tools directly.",
                when_not_to_use="For ultra-simple one-off CLI scripts that need no chaining.",
                inputs=["intent: CognitiveIntent", "payload: dict"],
                outputs=[
                    "PipelineExecutionResult: status, stages_completed, artifacts, confidence, evidence_ids"
                ],
                chain_before=[],
                chain_after=[],
                cli_example="python tools/master_orchestrator.py --intent repair --error 'TimeoutError'\npython tools/master_orchestrator.py --intent synthesis --demand 'Build rate limiter'\npython tools/master_orchestrator.py --intent audit",
                confidence_weight=0.97,
                cost_tokens="varies",
                requires_network=True,
                tags=["orchestrator", "control-plane", "autonomous", "central"],
            ),
        ),
    ]


def _build_orchestrator_cards_2() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            19,
            ToolKnowledgeCard(
                tool_id="lifecycle.script_execution_guide",
                tool_name="Script Execution Lifecycle Guide — When to Run Which Script",
                category="ORCHESTRATOR",
                file_path="tools/tool_knowledge_injector.py",
                intent_triggers=[
                    "when to run script",
                    "which script to run",
                    "script execution order",
                    "what runs first",
                    "when to run gap finder",
                    "when to run knowledge injector",
                    "when to run solution synthesizer",
                    "script trigger conditions",
                    "development workflow order",
                    "ci cd script order",
                    "before deploy what to run",
                    "after merge what to run",
                    "kono script kokhon run korbo",
                    "script gulo kokhon chalate hobe",
                    "kono script age chalano dorkar",
                    "script execution lifecycle",
                ],
                cognitive_intents=["AUDIT_RADAR", "EVOLUTION", "REPAIR", "FEATURE_SYNTHESIS"],
                description=(
                    "Complete decision guide for WHEN to run each SupremeAI script across all phases.\n\n"
                    "DEVELOPMENT PHASE (local coding):\n"
                    "  gap_finder.py → Run BEFORE committing. Catches dead code, missing tests, secrets.\n"
                    "  gap_miner/project_fingerprint.py → Run FIRST when starting a new feature synthesis.\n"
                    "  tool_knowledge_injector.py (dry-run) → Run after adding new tools to preview cards.\n\n"
                    "CI/CD PIPELINE (GitHub Actions):\n"
                    "  gap_finder.py → Runs on every PR push. Blocks merge if CRITICAL findings exist.\n"
                    "  autonomy/deploy_guard.py → Final CI gate before Render deploy. Mandatory.\n"
                    "  gap_miner/drift_detector.py → Weekly cron. Detects stale docs/schema mismatches.\n"
                    "  gap_miner/incident_replay.py → Runs immediately when CI fails.\n\n"
                    "AFTER INCIDENT / RUNTIME ERROR (REPAIR pipeline order):\n"
                    "  STEP 1: gap_miner/incident_replay.py → Parse error → get fingerprint.\n"
                    "  STEP 2: discovery_fabric/source_scout.py → Find open-source solutions.\n"
                    "  STEP 3: solution_synthesizer.py (dry-run) → Generate patch, no --apply yet.\n"
                    "  STEP 4: governance_policy validation → Validate patch target is allowlisted.\n"
                    "  STEP 5: solution_synthesizer.py --apply → Apply ONLY after all validation passes.\n\n"
                    "KNOWLEDGE & MEMORY OPERATIONS:\n"
                    "  tool_knowledge_injector.py --inject → When new Crown Jewel tools are added.\n"
                    "  knowledge_squeezer engine → For deep architectural decisions ONLY (not bug fixes).\n"
                    "  tool_knowledge_injector.py --verify → After injection to verify recall works.\n\n"
                    "EVOLUTION / SELF-IMPROVEMENT CYCLE:\n"
                    "  STEP 1: gap_finder.py → Baseline audit before evolution.\n"
                    "  STEP 2: knowledge_squeezer → Deep synthesis of improvement ideas.\n"
                    "  STEP 3: solution_synthesizer --apply → Apply approved changes.\n"
                    "  STEP 4: autonomy/deploy_guard.py → Final gate before deploy.\n"
                    "  STEP 5: tool_knowledge_injector.py --inject → Re-inject updated knowledge."
                ),
                when_to_use="Query this card whenever you need to decide WHICH script to run and IN WHAT ORDER for: development, CI failure, incident, or evolution cycle.",
                when_not_to_use="Do not use to get implementation details of each tool — query individual tool cards for that.",
                inputs=[
                    "situation: str (development | ci_failure | incident | evolution | knowledge_update)"
                ],
                outputs=[
                    "Ordered script execution sequence with trigger conditions and safety gates"
                ],
                chain_before=[],
                chain_after=[
                    "radar.gap_finder",
                    "radar.gap_miner.incident_replay",
                    "engine.solution_synthesizer",
                ],
                cli_example=(
                    "# DEVELOPMENT: Before committing\n"
                    "python tools/gap_finder.py . --output reports/gap-report.json\n\n"
                    "# CI FAILURE: Immediate incident analysis\n"
                    "python tools/gap_miner/incident_replay.py --log logs/ci_error.txt\n\n"
                    "# AFTER INCIDENT: Find open-source solution\n"
                    'python tools/discovery_fabric/supremeai_discovery/source_scout.py "asyncio timeout fix"\n\n'
                    "# KNOWLEDGE UPDATE: After adding new tools\n"
                    "python tools/tool_knowledge_injector.py --inject --verify\n\n"
                    "# PRE-DEPLOY GATE: Always last\n"
                    "python tools/autonomy/deploy_guard.py . --env-check"
                ),
                confidence_weight=0.99,
                cost_tokens="zero",
                requires_network=False,
                tags=[
                    "lifecycle",
                    "script-order",
                    "when-to-run",
                    "execution-guide",
                    "workflow",
                    "phase-trigger",
                ],
            ),
        ),
    ]


def _build_orchestrator_cards_3() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            20,
            ToolKnowledgeCard(
                tool_id="lifecycle.pipeline_split_merge_strategy",
                tool_name="Pipeline Split & Merge Strategy — When to Split, When to Merge",
                category="ORCHESTRATOR",
                file_path="tools/pipeline_recipe_compiler.py",
                intent_triggers=[
                    "when to split pipeline",
                    "when to merge pipeline",
                    "split merge strategy",
                    "pipeline convergence",
                    "parallel pipeline",
                    "merge branches",
                    "split pipeline stage",
                    "pipeline fork join",
                    "fan out fan in",
                    "pipeline split condition",
                    "when to converge",
                    "pipeline topology",
                    "kon porjone split korte hobe",
                    "kon stage e merge korte hobe",
                    "pipeline split merge",
                    "kobe split kobe merge",
                    "parallel execution when",
                    "convergence point pipeline",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS", "REPAIR", "AUDIT_RADAR", "EVOLUTION"],
                description=(
                    "Complete decision guide for WHEN to SPLIT and WHEN to MERGE pipeline stages.\n\n"
                    "SPLIT (Fork / Parallel Execution) — কখন Split করবে:\n"
                    "  1. INDEPENDENT PARALLEL DISCOVERY:\n"
                    "     source_scout fans out to GitHub+PyPI+npm+HuggingFace simultaneously.\n"
                    "     Split AFTER incident_replay outputs fingerprint → 4 parallel searches.\n"
                    "  2. MULTI-MODEL ADVERSARIAL SYNTHESIS (knowledge_squeezer Stage 1):\n"
                    "     DeepSeek + Claude + Gemini generate INDEPENDENTLY (no anchoring bias).\n"
                    "     Split: Each model gets same topic → generates without seeing others.\n"
                    "  3. MULTI-FILE INDEPENDENT PATCHES:\n"
                    "     solution_synthesizer splits when ≥2 INDEPENDENT issues in gap-report.\n"
                    "     Split condition: Issues affect different files with zero shared imports.\n"
                    "  4. AUDIT PARALLELISM:\n"
                    "     gap_finder splits into: test_coverage + security + quality + dead_code.\n"
                    "     All 4 run in parallel threads → merged into unified gap-report.json.\n\n"
                    "MERGE (Convergence / Reduce) — কখন Merge করবে:\n"
                    "  1. TRUST SCORING REDUCES CANDIDATES:\n"
                    "     After source_scout parallel branches → MERGE into trust_engine.\n"
                    "     Condition: All parallel searches done AND ≥1 result returned.\n"
                    "  2. ADVERSARIAL AUDIT CONVERGENCE (knowledge_squeezer Stage 2):\n"
                    "     After Stage 1 independent generation → MERGE all model outputs.\n"
                    "     Condition: All providers responded OR timed out with fallback.\n"
                    "  3. QUARANTINE GATE:\n"
                    "     After trust_engine → MERGE into quarantine (trust_score ≥ 0.70 required).\n"
                    "  4. SOLUTION PATCH MERGE:\n"
                    "     After split branches generate patches → MERGE into unified diff.\n"
                    "     Condition: ALL patches pass sandbox + governance. If ANY fails → BLOCK all.\n"
                    "  5. FINAL SYNTHESIS MERGE (knowledge_squeezer Stage 5):\n"
                    "     After Stages 1-4 → MERGE into final synthesis.\n"
                    "     Condition: ≥2 models agree on core principles (consensus ≥60%).\n"
                    "     If consensus <60% → DO NOT MERGE → escalate to human review.\n\n"
                    "TOPOLOGY BY PIPELINE TYPE:\n"
                    "  REPAIR: incident_replay → [SPLIT×4 source_scout] → [MERGE: trust] → quarantine → synthesizer → governance → apply\n"
                    "  SYNTHESIS: fingerprint → [SPLIT×N models] → [MERGE: adversarial] → [SPLIT: socratic] → [MERGE: reconstruct] → truth → distill → memory\n"
                    "  AUDIT: [SPLIT×4 gap scanners] → [MERGE: gap-report.json] → drift_detector\n"
                    "  EVOLUTION: proposal → governance → [SPLIT×3 benchmarks] → [MERGE: score] → canary → integrity → promote"
                ),
                when_to_use="Query when designing multi-stage pipelines to decide WHERE to insert parallel fan-out (SPLIT) and WHERE to insert convergence (MERGE) points.",
                when_not_to_use="Not for single-tool invocations or simple sequential pipelines with no parallelism.",
                inputs=[
                    "pipeline_type: str (repair | synthesis | audit | evolution)",
                    "stage: str",
                ],
                outputs=[
                    "Split/Merge topology map with trigger conditions and failure rollback rules"
                ],
                chain_before=["orchestrator.master_cognitive_orchestrator"],
                chain_after=[
                    "engine.discovery_fabric.source_scout",
                    "engine.knowledge_squeezer",
                    "radar.gap_finder",
                ],
                cli_example=(
                    "# Full split/merge pipeline via master orchestrator:\n"
                    "python tools/master_orchestrator.py --intent repair --error 'TimeoutError in ws_handler'\n"
                    "python tools/master_orchestrator.py --intent synthesis --demand 'Build zero-cost rate limiter'\n"
                    "python tools/master_orchestrator.py --intent audit"
                ),
                confidence_weight=0.97,
                cost_tokens="zero",
                requires_network=False,
                tags=[
                    "split",
                    "merge",
                    "pipeline",
                    "parallel",
                    "convergence",
                    "fork-join",
                    "topology",
                    "fan-out",
                    "fan-in",
                ],
            ),
        ),
    ]


def _build_orchestrator_cards_4() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            23,
            ToolKnowledgeCard(
                tool_id="lifecycle.pipeline_recipe_compiler",
                tool_name="Pipeline Recipe Compiler — Dynamic Pipeline Assembly",
                category="ORCHESTRATOR",
                file_path="tools/pipeline_recipe_compiler.py",
                intent_triggers=[
                    "compile pipeline",
                    "build pipeline recipe",
                    "pipeline assembly",
                    "dynamic pipeline",
                    "create pipeline from scratch",
                    "pipeline template",
                    "chain tools dynamically",
                    "pipeline builder",
                    "recipe compiler",
                    "tool chain compiler",
                    "assemble tool chain",
                    "pipeline recipe",
                    "dynamic tool chain",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS", "REPAIR", "AUDIT_RADAR", "EVOLUTION"],
                description=(
                    "Pipeline Recipe Compiler — assembles multi-tool execution pipelines dynamically.\n\n"
                    "WHEN TO USE:\n"
                    "  - master_orchestrator cannot find a pre-built recipe for a novel task.\n"
                    "  - Composing a CUSTOM pipeline from individual tool cards.\n"
                    "  - Task requires a HYBRID pipeline (e.g., repair + synthesis combined).\n"
                    "  - Testing a new pipeline topology before promoting to orchestrator.\n\n"
                    "WHEN NOT TO USE:\n"
                    "  - Standard REPAIR/SYNTHESIS/AUDIT intents → use master_orchestrator directly.\n"
                    "  - Single-tool invocations → invoke the tool directly.\n\n"
                    "COMPILATION PHASES:\n"
                    "  1. Intent Classification → REPAIR | SYNTHESIS | AUDIT | EVOLUTION | HYBRID\n"
                    "  2. Tool Card Query → Fetch relevant cards from ai_memory by intent\n"
                    "  3. Dependency Graph Build → DAG from chain_before/chain_after metadata\n"
                    "  4. Topology Optimization → Insert SPLIT points for parallel-capable stages\n"
                    "  5. Safety Injection → Add governance_policy before any mutation step\n"
                    "  6. Recipe Output → Ordered execution plan with fallback paths\n\n"
                    "MERGE TRIGGERS IN COMPILED RECIPES:\n"
                    "  - After ANY parallel fan-out group completes (all branches done or timeout)\n"
                    "  - Before ANY mutation step (patch apply, memory write, skill creation)\n"
                    "  - At confidence gates (trust_score ≥ threshold before proceeding)\n"
                    "  - At phase boundaries (discovery → synthesis → validation → apply)"
                ),
                when_to_use="Use when you need a custom tool chain for a novel task not covered by standard orchestrator intents.",
                when_not_to_use="Do not use for standard intents — master_orchestrator handles those more efficiently.",
                inputs=[
                    "intent: str",
                    "context: dict",
                    "available_tools: list (auto-discovered from ai_memory)",
                ],
                outputs=[
                    "ExecutionRecipe: ordered stages with split/merge topology, fallback paths, safety gates"
                ],
                chain_before=["orchestrator.master_cognitive_orchestrator"],
                chain_after=[
                    "engine.discovery_fabric.source_scout",
                    "engine.solution_synthesizer",
                    "radar.gap_finder",
                ],
                cli_example=(
                    "# Compile custom hybrid pipeline:\n"
                    "python tools/pipeline_recipe_compiler.py --intent hybrid --demand 'Fix AND improve rate limiter'\n\n"
                    "# Preview compiled recipe (dry-run):\n"
                    'python tools/pipeline_recipe_compiler.py --intent repair --context \'{"error": "TimeoutError"}\' --dry-run\n\n'
                    "# Export recipe as JSON:\n"
                    "python tools/pipeline_recipe_compiler.py --intent audit --export reports/audit_recipe.json"
                ),
                confidence_weight=0.93,
                cost_tokens="zero",
                requires_network=False,
                tags=["pipeline", "recipe", "compiler", "dynamic", "assembly", "dag", "topology"],
            ),
        ),
    ]


def _build_orchestrator_cards_5() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            33,
            ToolKnowledgeCard(
                tool_id="orchestration.agent_orchestrator",
                tool_name="Orchestration — Agent Orchestrator (FastAPI Periodic Task Scheduler)",
                category="ORCHESTRATOR",
                file_path="backend/core/orchestration/agent_orchestrator.py",
                intent_triggers=[
                    "schedule periodic task",
                    "fitness scoring schedule",
                    "health status endpoint",
                    "fastapi lifespan tasks",
                    "periodic background task",
                    "orchestrator startup",
                    "task scheduler backend",
                    "background job orchestrator",
                ],
                cognitive_intents=["EVOLUTION", "AUDIT_RADAR"],
                description=(
                    "FastAPI-integrated orchestrator that schedules periodic background tasks. "
                    "Key responsibilities: fitness scoring on schedule, health/status endpoint, "
                    "integrated with FastAPI lifespan (startup/shutdown hooks). "
                    "Coordinates all background maintenance loops."
                ),
                when_to_use="Always active — runs via FastAPI lifespan. Automatically starts fitness scoring, health checks on server startup.",
                when_not_to_use="Not called manually — lifecycle-managed by FastAPI.",
                inputs=["periodic_tasks: list[Callable]", "intervals: dict"],
                outputs=["Background task execution", "health endpoint at /orchestrator/health"],
                chain_before=[],
                chain_after=["evolution.fitness_engine", "autonomy.self_heal_loop"],
                cli_example="# Auto-started via FastAPI lifespan\n# GET /orchestrator/health",
                confidence_weight=0.93,
                cost_tokens="zero",
                requires_network=False,
                tags=["orchestrator", "fastapi", "lifespan", "scheduler", "background", "periodic"],
            ),
        ),
    ]


def _build_orchestrator_cards_6() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            34,
            ToolKnowledgeCard(
                tool_id="orchestration.swarm_orchestrator",
                tool_name="Orchestration — Swarm Orchestrator (Parallel Multi-Agent Swarm)",
                category="ORCHESTRATOR",
                file_path="backend/core/orchestration/swarm_orchestrator.py",
                intent_triggers=[
                    "swarm agents",
                    "parallel agents",
                    "fan out tasks",
                    "multi agent parallel execution",
                    "swarm intelligence",
                    "distributed task agents",
                    "agent swarm consensus",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS", "REPAIR"],
                description=(
                    "Manages parallel execution of multiple AI agents as a swarm. "
                    "Distributes subtasks across multiple agent instances simultaneously (fan-out), "
                    "collects results (fan-in), resolves conflicts via voting or trust scores, "
                    "and merges into unified output. "
                    "Optimized for zero-cost parallel execution via free-tier provider routing."
                ),
                when_to_use="Use when a task can be parallelized across multiple independent agents: multi-source research, parallel code generation, consensus voting.",
                when_not_to_use="Not for sequential dependent tasks. Not for tasks requiring shared mutable state.",
                inputs=["task: dict", "agent_count: int", "merge_strategy: str (vote|trust|first)"],
                outputs=["SwarmResult: merged_output, agent_responses, consensus_score"],
                chain_before=["orchestrator.master_cognitive_orchestrator"],
                chain_after=["knowledge_os.truth_hierarchy"],
                cli_example="from core.orchestration.swarm_orchestrator import SwarmOrchestrator; await SwarmOrchestrator().execute(task, agents=5)",
                confidence_weight=0.88,
                cost_tokens="low",
                requires_network=True,
                tags=["swarm", "parallel", "fan-out", "fan-in", "multi-agent", "consensus"],
            ),
        ),
    ]


def _build_orchestrator_cards_7() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            35,
            ToolKnowledgeCard(
                tool_id="orchestration.crew_departments",
                tool_name="Orchestration — Crew Departments (Domain-Specialized Agent Teams)",
                category="ORCHESTRATOR",
                file_path="backend/core/orchestration/crew_departments.py",
                intent_triggers=[
                    "crew ai departments",
                    "specialized agent teams",
                    "domain routing agents",
                    "dev team agent",
                    "business team agent",
                    "ux team agent",
                    "route to department",
                    "domain-specific agent",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS", "REPAIR", "EVOLUTION"],
                description=(
                    "CrewAI-style department routing with specialized agent teams. "
                    "Departments: DEV (code generation, debugging), BUSINESS (strategy, analysis), "
                    "UX (design, accessibility), OPS (deployment, monitoring). "
                    "Routes incoming tasks to the most appropriate department based on task type. "
                    "Each department has specialized prompts, tools, and model preferences."
                ),
                when_to_use="Use when a task has a clear domain (dev/business/ux/ops). Better than generic orchestrator for domain-specific tasks.",
                when_not_to_use="Not for cross-domain tasks — use master_cognitive_orchestrator for those.",
                inputs=["task: dict", "domain: str (dev|business|ux|ops|auto-detect)"],
                outputs=["DepartmentResult: output, department_used, confidence"],
                chain_before=["orchestrator.master_cognitive_orchestrator"],
                chain_after=["evolution.evolution_engine"],
                cli_example="from core.orchestration.crew_departments import CrewDepartments; await CrewDepartments().route(task)",
                confidence_weight=0.87,
                cost_tokens="low",
                requires_network=True,
                tags=["crew", "departments", "specialized", "routing", "domain", "teams"],
            ),
        ),
    ]


def _build_orchestrator_cards_8() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            36,
            ToolKnowledgeCard(
                tool_id="orchestration.cloud_sandbox",
                tool_name="Orchestration — Cloud Sandbox Orchestrator (Safe Code Execution)",
                category="ORCHESTRATOR",
                file_path="backend/core/orchestration/cloud_sandbox_orchestrator.py",
                intent_triggers=[
                    "cloud sandbox execution",
                    "safe code execution",
                    "isolated execution environment",
                    "sandbox orchestrator",
                    "run untrusted code safely",
                    "sandboxed agent execution",
                    "validate patch in sandbox",
                ],
                cognitive_intents=["EVOLUTION", "REPAIR"],
                description=(
                    "Orchestrates code execution in isolated cloud sandbox environments. "
                    "Prevents untrusted or AI-generated code from affecting production systems. "
                    "Used for: testing evolution candidates, running user-submitted code, "
                    "validating patches before application. Integrates with microvm_sandbox for isolation."
                ),
                when_to_use="Always use before applying any AI-generated code patch to production. Use for running user-submitted scripts safely.",
                when_not_to_use="Not for production trusted code — overhead too high for normal execution.",
                inputs=["code: str", "language: str", "timeout: int (seconds)", "env_vars: dict"],
                outputs=["SandboxResult: stdout, stderr, exit_code, security_violations"],
                chain_before=["shield.governance_policy"],
                chain_after=["shield.artifact_integrity", "evolution.self_updater"],
                cli_example="from core.orchestration.cloud_sandbox_orchestrator import CloudSandboxOrchestrator; await CloudSandboxOrchestrator().run(code, language='python')",
                confidence_weight=0.94,
                cost_tokens="zero",
                requires_network=False,
                tags=["sandbox", "cloud", "isolation", "safe-execution", "microvm", "security"],
            ),
        ),
    ]


def build_orchestrator_cards() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        *_build_orchestrator_cards_1(),
        *_build_orchestrator_cards_2(),
        *_build_orchestrator_cards_3(),
        *_build_orchestrator_cards_4(),
        *_build_orchestrator_cards_5(),
        *_build_orchestrator_cards_6(),
        *_build_orchestrator_cards_7(),
        *_build_orchestrator_cards_8(),
    ]
