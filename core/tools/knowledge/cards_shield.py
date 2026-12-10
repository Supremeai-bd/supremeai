from __future__ import annotations

try:
    from tools.knowledge.cards import ToolKnowledgeCard
except ImportError:
    from .cards import ToolKnowledgeCard

# বাংলা মন্তব্য: SHIELD ক্যাটাগরির কার্ড-ডেটা; মূল order index অক্ষত রাখা হয়েছে.


def _build_shield_cards_1() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            4,
            ToolKnowledgeCard(
                tool_id="shield.governance_policy",
                tool_name="Governance Policy — Allowlist-First Security Kernel",
                category="SHIELD",
                file_path="backend/core/security/governance_policy.py",
                intent_triggers=[
                    "check if safe to modify",
                    "can I change this file",
                    "is this target allowed",
                    "governance check",
                    "allowlist validation",
                    "block sensitive file",
                ],
                cognitive_intents=["REPAIR", "EVOLUTION", "FEATURE_SYNTHESIS"],
                description="Centralized allowlist-first governance kernel. Validates every proposed code change against explicit allowlist namespaces (skills/, adapters/, brain/) and immutable protected denylist (core/security/, billing/, api/dependencies.py). MUST be called before any automated code modification.",
                when_to_use="Always call BEFORE applying any automated patch, skill creation, or evolution proposal. It is the mandatory safety gate.",
                when_not_to_use="Never skip this check — there are no exceptions.",
                inputs=["target_path: str"],
                outputs=["(is_allowed: bool, reason: str)"],
                chain_before=["solution_synthesizer", "knowledge_squeezer"],
                chain_after=["evolution.canary_manager", "evolution.benchmark_runner"],
                cli_example="from core.security.governance_policy import get_governance_policy; get_governance_policy().validate_evolution_target('skills/my_tool.py')",
                confidence_weight=1.0,
                cost_tokens="zero",
                requires_network=False,
                tags=["security", "governance", "mandatory", "zero-cost", "offline"],
            ),
        ),
        (
            5,
            ToolKnowledgeCard(
                tool_id="shield.artifact_integrity",
                tool_name="Artifact Integrity Gate — SHA-256 Verification",
                category="SHIELD",
                file_path="backend/evolution/artifact_integrity.py",
                intent_triggers=[
                    "verify integrity",
                    "sha256 check",
                    "tamper detection",
                    "pre-install check",
                    "hash verification",
                    "supply chain security",
                ],
                cognitive_intents=["EVOLUTION"],
                description="SHA-256 hash verification gate that prevents tampered or corrupted artifacts from being installed into the SupremeAI production environment. Runs as 4th defense-in-depth layer in the evolution pipeline.",
                when_to_use="Always before promoting any canary artifact to production.",
                when_not_to_use="Not for runtime error analysis.",
                inputs=["artifact_path: str", "expected_hash: str (optional)"],
                outputs=["ArtifactIntegrityResult: passed, hash, tampered"],
                chain_before=["evolution.benchmark_runner"],
                chain_after=["evolution.canary_manager promotion"],
                cli_example="from evolution.artifact_integrity import ArtifactIntegrityGate; ArtifactIntegrityGate().verify('artifacts/skill_v2.py')",
                confidence_weight=0.99,
                cost_tokens="zero",
                requires_network=False,
                tags=["security", "integrity", "sha256", "supply-chain"],
            ),
        ),
    ]


def _build_shield_cards_2() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            12,
            ToolKnowledgeCard(
                tool_id="knowledge_os.knowledge_firewall",
                tool_name="Knowledge OS — Knowledge Firewall",
                category="SHIELD",
                file_path="tools/knowledge_os/supremeai_knowledge_os/knowledge_firewall.py",
                intent_triggers=[
                    "prevent memory poisoning",
                    "block prompt injection",
                    "knowledge security",
                    "filter malicious knowledge",
                    "memory integrity",
                ],
                cognitive_intents=["REPAIR", "FEATURE_SYNTHESIS", "AUDIT_RADAR"],
                description="Guards ai_memory from prompt injection attacks, memory poisoning, and adversarial knowledge insertion. Filters new knowledge before permanent storage.",
                when_to_use="Always active — integrated into memory ingestion pipeline.",
                when_not_to_use="Never bypass this in production.",
                inputs=["knowledge_item: dict"],
                outputs=["FirewallResult: CLEAR | BLOCKED with threat_type"],
                chain_before=["knowledge_os.truth_hierarchy"],
                chain_after=["memory.ai_memory ingestion"],
                cli_example="from supremeai_knowledge_os.knowledge_firewall import KnowledgeFirewall; KnowledgeFirewall().inspect(item)",
                confidence_weight=0.98,
                cost_tokens="zero",
                requires_network=False,
                tags=["security", "firewall", "anti-injection", "mandatory", "offline"],
            ),
        ),
        (
            18,
            ToolKnowledgeCard(
                tool_id="autonomy.deploy_guard",
                tool_name="Autonomy Pack — Deploy Guard",
                category="SHIELD",
                file_path="tools/autonomy/tools/deploy_guard.py",
                intent_triggers=[
                    "pre-deploy check",
                    "safe to deploy",
                    "deployment gate",
                    "CI gate",
                    "validate before deploy",
                    "deploy safety",
                ],
                cognitive_intents=["EVOLUTION"],
                description="Validates readiness before any production deployment: checks test coverage, security scans, environment variable completeness, and governance policy clearance.",
                when_to_use="Always as final gate in CI/CD before any git push to production or Render deploy.",
                when_not_to_use="Not a development-time tool.",
                inputs=["project_root: str", "env_vars: list[str]"],
                outputs=["DeployReadinessReport: gates_passed, gates_failed, blocking_issues"],
                chain_before=["shield.governance_policy", "shield.artifact_integrity"],
                chain_after=["deployment"],
                cli_example="python tools/autonomy/deploy_guard.py . --env-check",
                confidence_weight=0.95,
                cost_tokens="zero",
                requires_network=False,
                tags=["deployment", "safety", "ci-cd", "gate"],
            ),
        ),
    ]


def _build_shield_cards_3() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        (
            44,
            ToolKnowledgeCard(
                tool_id="intelligence.autonomous_red_team",
                tool_name="Intelligence — Autonomous Red Team (AI Vulnerability Simulator)",
                category="SHIELD",
                file_path="tools/intelligence_extensions/supremeai_intelligence/autonomous_red_team.py",
                intent_triggers=[
                    "red team ai",
                    "adversarial attack simulation",
                    "security test ai system",
                    "prompt injection test",
                    "jailbreak test",
                    "autonomous red team",
                    "ai vulnerability scan",
                    "memory poisoning test",
                ],
                cognitive_intents=["AUDIT_RADAR", "EVOLUTION"],
                description=(
                    "Runs autonomous adversarial attacks against SupremeAI to find vulnerabilities. "
                    "Tests: prompt injection, jailbreak attempts, memory poisoning, governance bypass. "
                    "Generates attack vectors, executes in sandbox, records successes/failures. "
                    "Results feed back into governance_policy and knowledge_firewall improvements."
                ),
                when_to_use="Run monthly or before any major release as a security health check. Also run after adding new tools that handle external input.",
                when_not_to_use="Never run against production without isolated sandbox. Use cloud_sandbox_orchestrator only.",
                inputs=["target_surface: str (memory|governance|api|llm)", "attack_budget: int"],
                outputs=["RedTeamReport: vulnerabilities_found, severity, recommended_fixes"],
                chain_before=["orchestration.cloud_sandbox"],
                chain_after=["shield.governance_policy", "knowledge_os.knowledge_firewall"],
                cli_example="from supremeai_intelligence.autonomous_red_team import AutonomousRedTeam; AutonomousRedTeam().attack(target='memory', budget=50)",
                confidence_weight=0.89,
                cost_tokens="low",
                requires_network=False,
                tags=["red-team", "adversarial", "security", "attack-simulation", "vulnerability"],
            ),
        ),
        (
            49,
            ToolKnowledgeCard(
                tool_id="radar.gap_miner.security_config_miner",
                tool_name="Gap Miner — Security Config Miner (Hardcoded Secret & Gitignore Scanner)",
                category="SHIELD",
                file_path="tools/gap_miner/tools/security_config_miner.py",
                intent_triggers=[
                    "scan hardcoded secrets",
                    "security config miner",
                    "gitignore missing rules",
                    "credential detection scan",
                    "sensitive filename check",
                    "api key hardcoded check",
                    "security hygiene scan",
                ],
                cognitive_intents=["AUDIT_RADAR"],
                description=(
                    "Read-only security and config hygiene scanner. Never prints secret values. "
                    "Detects: (1) sensitive filenames (.env, id_rsa, credentials.json), "
                    "(2) possible hardcoded credentials (credential-like assignments >=16 chars), "
                    "(3) missing .gitignore rules (.env, *.pem, *.key). "
                    "Lightweight alternative to full gap_finder for security-only scans."
                ),
                when_to_use="Run before every commit and on every new repository setup. Faster than full gap_finder for security-only checks.",
                when_not_to_use="Not a replacement for full gap_finder — only catches credential/config issues.",
                inputs=["root: str (project root, default '.')", "--out: str"],
                outputs=["security_config.json: {issues: [{severity, type, path}], count}"],
                chain_before=[],
                chain_after=["engine.solution_synthesizer"],
                cli_example="python tools/gap_miner/tools/security_config_miner.py . --out reports/security_config.json",
                confidence_weight=0.94,
                cost_tokens="zero",
                requires_network=False,
                tags=["security", "secrets", "gitignore", "credentials", "offline", "scan"],
            ),
        ),
    ]


def build_shield_cards() -> list[tuple[int, ToolKnowledgeCard]]:
    return [
        *_build_shield_cards_1(),
        *_build_shield_cards_2(),
        *_build_shield_cards_3(),
    ]
