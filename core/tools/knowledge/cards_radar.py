from __future__ import annotations

try:
    from tools.knowledge.cards import ToolKnowledgeCard
except ImportError:
    from .cards import ToolKnowledgeCard

# বাংলা মন্তব্য: RADAR ক্যাটাগরির কার্ড-ডেটা; মূল order index অক্ষত রাখা হয়েছে.


def _build_radar_cards_1() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            0,
            ToolKnowledgeCard(
                tool_id="radar.gap_finder",
                tool_name="Universal Gap Finder",
                category="RADAR",
                file_path="tools/gap_finder.py",
                intent_triggers=[
                    "find gaps",
                    "detect missing",
                    "scan codebase",
                    "audit code quality",
                    "check test coverage",
                    "find dead code",
                    "unused imports",
                    "bare except",
                    "missing docstring",
                    "hardcoded secret",
                    "missing error handling",
                ],
                cognitive_intents=["AUDIT_RADAR"],
                description="Offline static analysis engine that scans the entire SupremeAI codebase for gaps, anti-patterns, security issues, missing tests, dead code, and quality regressions without network access or token cost.",
                when_to_use="Run before any major refactoring, after merging new code, on CI schedule, or when system health degrades.",
                when_not_to_use="Do not use for runtime dynamic errors or for finding solutions — use solution_synthesizer instead.",
                inputs=[
                    "project_root: str",
                    "output_path: str (optional)",
                    "severity_filter: str (optional)",
                ],
                outputs=[
                    "gap-report.json with critical/high/medium/low findings",
                    "categories: test_coverage, security, quality, dead_code",
                ],
                chain_before=[],
                chain_after=[
                    "discovery_fabric.source_scout",
                    "solution_synthesizer",
                    "gap_miner.safe_autofix_plan",
                ],
                cli_example="python tools/gap_finder.py . --output reports/gap-report.json",
                confidence_weight=0.97,
                cost_tokens="zero",
                requires_network=False,
                tags=["static-analysis", "offline", "zero-cost", "security", "quality"],
            ),
        ),
        (
            1,
            ToolKnowledgeCard(
                tool_id="radar.gap_miner.project_fingerprint",
                tool_name="Gap Miner — Project Fingerprint",
                category="RADAR",
                file_path="tools/gap_miner/tools/project_fingerprint.py",
                intent_triggers=[
                    "project DNA",
                    "codebase map",
                    "ecosystem snapshot",
                    "what stack do we use",
                    "count files",
                    "language breakdown",
                    "dependency inventory",
                ],
                cognitive_intents=["AUDIT_RADAR", "FEATURE_SYNTHESIS"],
                description="Generates a complete DNA fingerprint of the SupremeAI project: language stats, file counts, service names, dependency graph, and technology ecosystem. Used as the first stage of the synthesis pipeline.",
                when_to_use="Always run as first stage of Feature Synthesis pipeline. Also useful before onboarding new tools to understand impact.",
                when_not_to_use="Not needed for runtime error repair.",
                inputs=["project_root: str"],
                outputs=["fingerprint.json: langs, services, file_count, dependencies, ecosystem"],
                chain_before=[],
                chain_after=["knowledge_squeezer.engine", "gap_miner.context_packager"],
                cli_example="python tools/gap_miner/project_fingerprint.py .",
                confidence_weight=0.99,
                cost_tokens="zero",
                requires_network=False,
                tags=["dna", "fingerprint", "offline", "zero-cost"],
            ),
        ),
    ]


def _build_radar_cards_2() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            2,
            ToolKnowledgeCard(
                tool_id="radar.gap_miner.incident_replay",
                tool_name="Gap Miner — Incident Replay",
                category="RADAR",
                file_path="tools/gap_miner/tools/incident_replay.py",
                intent_triggers=[
                    "replay incident",
                    "analyze error log",
                    "debug crash",
                    "parse traceback",
                    "find root cause from log",
                    "what caused the failure",
                    "incident post-mortem",
                ],
                cognitive_intents=["REPAIR"],
                description="Parses error logs and tracebacks from CI/CD, Render, Sentry, or local runs to extract structured error fingerprints and root cause hypotheses. First step in the self-healing pipeline.",
                when_to_use="Immediately when a runtime error, CI failure, or Sentry alert arrives. Always the first step in REPAIR pipeline.",
                when_not_to_use="Not for proactive code quality audits — use gap_finder for that.",
                inputs=["log_path: str OR error_text: str"],
                outputs=[
                    "incident_fingerprint.json: error_type, traceback, affected_files, root_cause_hypothesis"
                ],
                chain_before=[],
                chain_after=[
                    "discovery_fabric.source_scout",
                    "knowledge_os.knowledge_quarantine",
                    "solution_synthesizer",
                ],
                cli_example="python tools/gap_miner/incident_replay.py --log logs/sentry_error.txt",
                confidence_weight=0.93,
                cost_tokens="zero",
                requires_network=False,
                tags=["incident", "repair", "debugging", "offline"],
            ),
        ),
        (
            3,
            ToolKnowledgeCard(
                tool_id="radar.gap_miner.drift_detector",
                tool_name="Gap Miner — Drift Detector",
                category="RADAR",
                file_path="tools/gap_miner/tools/drift_detector.py",
                intent_triggers=[
                    "documentation drift",
                    "api docs outdated",
                    "README stale",
                    "schema changed",
                    "swagger mismatch",
                    "docs not matching code",
                ],
                cognitive_intents=["AUDIT_RADAR"],
                description="Detects drift between actual codebase implementation and documentation/schemas. Finds stale READMEs, mismatched API specs, and outdated inline comments.",
                when_to_use="On weekly schedule or before public API releases.",
                when_not_to_use="Not for code quality issues — use gap_finder for that.",
                inputs=["project_root: str", "docs_path: str (optional)"],
                outputs=["drift_report.json: stale_files, mismatches, severity"],
                chain_before=["radar.gap_finder"],
                chain_after=["solution_synthesizer"],
                cli_example="python tools/gap_miner/drift_detector.py .",
                confidence_weight=0.89,
                cost_tokens="zero",
                requires_network=False,
                tags=["docs", "drift", "offline", "audit"],
            ),
        ),
    ]


def _build_radar_cards_3() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            15,
            ToolKnowledgeCard(
                tool_id="intelligence.failure_pattern_miner",
                tool_name="Intelligence Extensions — Failure Pattern Miner",
                category="RADAR",
                file_path="tools/intelligence_extensions/supremeai_intelligence/failure_pattern_miner.py",
                intent_triggers=[
                    "learn from failure",
                    "mine error patterns",
                    "ci failure analysis",
                    "what goes wrong repeatedly",
                    "failure fingerprint",
                    "recurring bug",
                ],
                cognitive_intents=["AUDIT_RADAR", "REPAIR"],
                description="Mines CI logs, rollback history, Sentry incidents, and rejected patches to build reusable failure fingerprints and prevention rules. Prevents the same failure from occurring twice.",
                when_to_use="After every failed CI run, rollback event, or rejected patch. Runs as background AUDIT task.",
                when_not_to_use="Not for real-time repair — use incident_replay for that.",
                inputs=["log_sources: list[str]", "window_days: int (default 30)"],
                outputs=["FailurePatternReport: patterns, fingerprints, prevention_rules"],
                chain_before=["radar.gap_miner.incident_replay"],
                chain_after=["memory.ai_memory ingestion"],
                cli_example="from supremeai_intelligence.failure_pattern_miner import FailurePatternMiner; FailurePatternMiner().mine(log_dir='logs/')",
                confidence_weight=0.92,
                cost_tokens="zero",
                requires_network=False,
                tags=["failure", "patterns", "learning", "offline"],
            ),
        ),
        (
            22,
            ToolKnowledgeCard(
                tool_id="lifecycle.gap_finder_schedule",
                tool_name="Gap Finder Execution Schedule — When & How Often to Run",
                category="RADAR",
                file_path="tools/gap_finder.py",
                intent_triggers=[
                    "how often run gap finder",
                    "gap finder schedule",
                    "when gap finder",
                    "gap finder ci schedule",
                    "weekly gap scan",
                    "pre-commit gap check",
                    "gap finder trigger",
                    "code audit schedule",
                    "when to audit code",
                    "automatic gap scan",
                    "gap finder cron",
                    "quality check schedule",
                ],
                cognitive_intents=["AUDIT_RADAR"],
                description=(
                    "Gap Finder execution schedule and trigger conditions:\n\n"
                    "MANDATORY TRIGGERS (never skip):\n"
                    "  1. PRE-COMMIT (local): Before every git commit on feature branches.\n"
                    "     CRITICAL findings → fix before commit. Do NOT bypass with --no-verify.\n"
                    "  2. CI/CD PR CHECK: Runs on every pull_request GitHub Action automatically.\n"
                    "     Blocks merge if CRITICAL findings exist. Reports uploaded as CI artifacts.\n"
                    "  3. POST-MERGE (main branch): After every merge to main.\n"
                    "     Catches regressions. Triggers incident_replay automatically via CI.\n\n"
                    "SCHEDULED TRIGGERS:\n"
                    "  4. WEEKLY FULL AUDIT (Sunday midnight UTC): Full codebase scan.\n"
                    "     Output: reports/weekly-gap-{date}.json\n"
                    "  5. PRE-DEPLOY: Must complete with zero CRITICAL before deploy_guard.py runs.\n"
                    "     deploy_guard checks gap-report.json freshness (<24h).\n\n"
                    "ON-DEMAND TRIGGERS:\n"
                    "  6. AFTER MAJOR REFACTOR: Any time >50 files changed in one session.\n"
                    "  7. AFTER DEPENDENCY UPGRADE: After pip/npm major version bumps.\n"
                    "  8. BEFORE PHASE MILESTONE: Before closing any Phase (2→3, 3→4 etc.)\n\n"
                    "SEVERITY GATES:\n"
                    "  CRITICAL → Blocks CI merge. Fix immediately.\n"
                    "  HIGH     → Blocks production deploy. Fix before next release.\n"
                    "  MEDIUM   → Warning only. Fix within sprint.\n"
                    "  LOW      → Informational. Add to backlog."
                ),
                when_to_use="Use to determine the correct gap_finder run frequency and trigger for any given situation.",
                when_not_to_use="Do not run inside hot path of user-facing API requests — offline/background tool only.",
                inputs=["project_root: str", "--output: str", "--severity: str (optional)"],
                outputs=["gap-report.json categorized by severity: critical/high/medium/low"],
                chain_before=[],
                chain_after=["radar.gap_miner.incident_replay", "engine.solution_synthesizer"],
                cli_example=(
                    "# Pre-commit scan:\n"
                    "python tools/gap_finder.py . --output reports/gap-report.json\n\n"
                    "# Only CRITICAL and HIGH:\n"
                    "python tools/gap_finder.py . --severity high --output reports/gap-high.json\n\n"
                    "# Weekly audit with date:\n"
                    "python tools/gap_finder.py . --output reports/weekly-gap-$(date +%Y%m%d).json"
                ),
                confidence_weight=0.98,
                cost_tokens="zero",
                requires_network=False,
                tags=["gap-finder", "schedule", "cron", "pre-commit", "ci", "audit-schedule"],
            ),
        ),
    ]


def _build_radar_cards_4() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            41,
            ToolKnowledgeCard(
                tool_id="autonomy.maintenance_watchdog",
                tool_name="Autonomy — Maintenance Watchdog (Tech Debt & Large File Scanner)",
                category="RADAR",
                file_path="tools/autonomy/tools/maintenance_watchdog.py",
                intent_triggers=[
                    "maintenance watchdog",
                    "find tech debt",
                    "large files scan",
                    "todo fixme finder",
                    "find debt markers",
                    "codebase maintenance health",
                    "technical debt report",
                    "find hacky code",
                    "code smell finder",
                ],
                cognitive_intents=["AUDIT_RADAR"],
                description=(
                    "Scans codebase for maintenance red flags: "
                    "(1) Large files (>300KB) that need splitting, "
                    "(2) Technical debt markers: TODO, FIXME, XXX, HACK across all code files. "
                    "Outputs prioritized list of large files and debt markers with line numbers. "
                    "Recommendations: split large files, convert TODOs to tracked GitHub issues."
                ),
                when_to_use="Run weekly or as part of autonomy_cycle. Run before sprint planning to prioritize tech debt.",
                when_not_to_use="Not for security scanning — use security_config_miner or gap_finder for that.",
                inputs=["project: str (project root)", "--output: str"],
                outputs=["maintenance.json: {large_files, debt_markers, recommendations}"],
                chain_before=[],
                chain_after=["engine.solution_synthesizer"],
                cli_example="python tools/autonomy/tools/maintenance_watchdog.py . --output reports/maintenance.json",
                confidence_weight=0.88,
                cost_tokens="zero",
                requires_network=False,
                tags=["maintenance", "tech-debt", "todo", "large-files", "watchdog", "offline"],
            ),
        ),
        (
            48,
            ToolKnowledgeCard(
                tool_id="radar.gap_miner.safe_autofix_plan",
                tool_name="Gap Miner — Safe Autofix Plan (Ranked Remediation Planner)",
                category="RADAR",
                file_path="tools/gap_miner/tools/safe_autofix_plan.py",
                intent_triggers=[
                    "safe autofix plan",
                    "remediation plan ranked",
                    "autofix prioritized",
                    "patch execution plan",
                    "fix order priority",
                    "what to fix first",
                    "remediation priority table",
                ],
                cognitive_intents=["REPAIR"],
                description=(
                    "Generates a ranked, patch-ready remediation plan from gap-report.json. "
                    "Sorts findings by severity (CRITICAL > HIGH > MEDIUM > LOW > INFO). "
                    "Outputs Markdown table with: Priority, Severity, Path, Finding, Suggested Change. "
                    "Includes autonomous execution policy: "
                    "SAFE TO AUTOMATE: formatting, report generation, adding missing tests. "
                    "HUMAN APPROVAL REQUIRED: auth, secrets, DB migrations, deployments. "
                    "NEVER edits source code directly — planning tool only."
                ),
                when_to_use="Run immediately after gap_finder.py to convert the raw report into an ordered action plan. ALWAYS use before solution_synthesizer.",
                when_not_to_use="Not a code-editing tool — planning only.",
                inputs=[
                    "report: str (path to gap-report.json)",
                    "--out: str (default reports/autofix-plan.md)",
                ],
                outputs=["autofix-plan.md: prioritized remediation table + automation policy"],
                chain_before=["radar.gap_finder"],
                chain_after=["engine.solution_synthesizer"],
                cli_example="python tools/gap_miner/tools/safe_autofix_plan.py reports/gap-report.json --out reports/autofix-plan.md",
                confidence_weight=0.96,
                cost_tokens="zero",
                requires_network=False,
                tags=["autofix", "plan", "remediation", "priority", "offline", "safe"],
            ),
        ),
    ]


def _build_radar_cards_5() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            50,
            ToolKnowledgeCard(
                tool_id="radar.gap_miner.context_packager",
                tool_name="Gap Miner — Context Packager (Ranked AI Context Navigator)",
                category="RADAR",
                file_path="tools/gap_miner/tools/context_packager.py",
                intent_triggers=[
                    "pack context for ai",
                    "context navigator",
                    "project summary for llm",
                    "relevant files context",
                    "context packager",
                    "ai navigation summary",
                    "project tree for llm synthesis",
                ],
                cognitive_intents=["FEATURE_SYNTHESIS", "REPAIR"],
                description=(
                    "Packages a navigation-oriented context summary of the project for LLM consumption. "
                    "Selects most relevant files based on importance scoring "
                    "(file name importance + keyword relevance + file size). "
                    "Output is structured Markdown with project tree and selected file summaries. "
                    "Gives the AI a high-quality codebase snapshot before synthesis tasks."
                ),
                when_to_use="Run as first step of FEATURE_SYNTHESIS to give the LLM accurate project context. Also run before solution_synthesizer for better patch quality.",
                when_not_to_use="Not a source-of-truth replacement — navigation aid only.",
                inputs=["project_root: str", "--max-files: int (default 50)"],
                outputs=["context_pack.md: project tree + top N most relevant files"],
                chain_before=["radar.gap_miner.project_fingerprint"],
                chain_after=["engine.solution_synthesizer", "engine.knowledge_squeezer"],
                cli_example="python tools/gap_miner/tools/context_packager.py . --max-files 50 --out reports/context_pack.md",
                confidence_weight=0.88,
                cost_tokens="zero",
                requires_network=False,
                tags=["context", "packager", "llm", "navigation", "offline"],
            ),
        ),
    ]


def build_radar_cards() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        *_build_radar_cards_1(),
        *_build_radar_cards_2(),
        *_build_radar_cards_3(),
        *_build_radar_cards_4(),
        *_build_radar_cards_5(),
    ]
