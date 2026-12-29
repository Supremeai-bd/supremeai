import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

import { registerSystemTools } from "./system.tools.js";
import { registerSystemSummaryTools } from "./system.summary.tools.js";
import { registerArchitectureGapTools } from "./architecture.tools.js";
import { registerRenderTools } from "./render.tools.js";
import { registerGitHubTools } from "./github.tools.js";
import { registerSupabaseTools } from "./supabase.tools.js";
import { registerRedisTools } from "./redis.tools.js";
import { registerCloudflareTools } from "./cloudflare.tools.js";
import { registerInfisicalTools } from "./infisical.tools.js";
import { registerAITools } from "./ai.tools.js";
import { registerNotifyTools } from "./notify.tools.js";
import { registerMiscTools } from "./misc.tools.js";
import { registerPolicyTools } from "./policy.tools.js";
import { registerToolPolicyTools } from "./tool-policy.tools.js";
import { registerPolicyRulesTools } from "./policy-rules.tools.js";
import { registerConfigRegistryTools } from "./config-registry.tools.js";
import { registerToolCapabilitiesTools } from "./tool-capabilities.tools.js";
import { registerActionTools } from "./action.tools.js";
import { registerAutonomyTools } from "./autonomy.tools.js";
import { registerDynamicTools } from "../dynamic/tool.registry.js";
import { registerContext7Adapter } from "../dynamic/context7.adapter.js";
import { registerTenantTools } from "./tenant.tools.js";
import { registerClientTools } from "./client.tools.js";
import { registerSlotTools } from "./slot.tools.js";
import { registerSourceTools } from "./source.tools.js";
import { registerKnowledgeTools } from "./knowledge.tools.js";
import { registerMemoryTools } from "./memory.tools.js";
import { registerFederationTools } from "./federation.tools.js";
import { registerAgentReviewWorkflowTools } from "./agent_review_workflow.tools.js";
import { registerGuardianTools } from "./guardian.tools.js";
import { registerAgentTools } from "./agent.tools.js";
import { registerOrchestratorTools } from "./orchestrator.tools.js";
import { registerTeleportTools } from "./teleport.tools.js";
import { registerDevtoolsTools } from "./devtools.tools.js";
import { registerIntelligenceTools } from "./intelligence.tools.js";
import { registerGraphifyTools } from "./graphify.tools.js";
import type { MemorySubAdapter } from "../adapters/memory/index.js";

import { registerUnifiedStatusTool } from "./unified.status.tools.js";
import { registerParityTools } from "./parity.tools.js";
import { registerDeepHealthTools } from "./deep.health.tools.js";
import { registerAgentBootstrapTools } from "./agent.bootstrap.tools.js";
import { registerHarnessTools } from "./harness.tools.js";
import { registerDiagnosticTools } from "./diagnostic.tools.js";
import { registerLearningTools } from "./learning.tools.js";
import { registerRemediationTools } from "./remediation.tools.js";
import { registerPlanningTools } from "./planning.tools.js";
import { registerTinyBrainTools } from "./tiny_brain.tools.js";
import { registerHuggingFaceTools } from "./huggingface.tools.js";
import { registerColabTools } from "./colab.tools.js";
import { registerMasterDiagnoseTools } from "./master_diagnose.tools.js";
import { registerIntegrationTools } from "./integrations.tools.js";

/**
 * Registers all MCP tools with the server.
 * Tools are grouped by domain.
 */
export async function registerAllTools(
  server: McpServer,
  memoryAdapter?: MemorySubAdapter,
): Promise<void> {
  // ── Unified Observability Hub (S0.4 status tool)
  await registerUnifiedStatusTool(server);

  // ── Master Autonomous Diagnostic Orchestrator (system_deep_diagnose)
  await registerMasterDiagnoseTools(server);

  // ── Evidence-based release diagnosis (provider health is not release proof)
  await registerDiagnosticTools(server);

  // ── Learning & Memory Quality Gate (Phase 4)
  await registerLearningTools(server);

  // ── Safe Remediation (Phase 6)
  await registerRemediationTools(server);

  // ── DAG Execution Planning & Post-Action Verification Engine
  await registerPlanningTools(server);

  // ── System Tools
  await registerSystemTools(server);
  await registerSystemSummaryTools(server);
  await registerArchitectureGapTools(server);
  await registerPolicyTools(server);
  // ── Dynamic Tool Access System (Phase 1) — admin-driven policy tools
  await registerToolPolicyTools(server);
  // ── Dynamic Policy Rules (Phase 2) — admin-driven rule overrides
  await registerPolicyRulesTools(server);
  // ── Dynamic Config Registry (Phase 3) — admin-driven config overrides
  await registerConfigRegistryTools(server);
  // ── Rule 12 Hard Cut — tool_capabilities SSOT admin tools
  await registerToolCapabilitiesTools(server);
  await registerActionTools(server);
  await registerAutonomyTools(server);

  // ── Multi-Tenant Tools (admin/customer management)
  await registerTenantTools(server);
  await registerClientTools(server);
  // #48: Verified Slot Architecture — slot lifecycle + audit management plane.
  await registerSlotTools(server);
  await registerFederationTools(server);
  await registerAgentReviewWorkflowTools(server);

  // ── PR Guardian (improvement-gated merge automation)
  await registerGuardianTools(server);

  // ── Agent Slot Heartbeat (issue #1402 — real-time online status)
  await registerAgentTools(server);

  // ── Orchestrator Dispatch (issue #1803 — event → role → heartbeat → assign)
  await registerOrchestratorTools(server);

  // ── Supreme Teleport Phase 1 (Gate T-1 — issues #581/#1544: dispatch/list/report/heartbeat)
  await registerTeleportTools(server);

  // ── Provider Adapter Tools
  await registerRenderTools(server);
  await registerGitHubTools(server);
  await registerSupabaseTools(server);
  await registerRedisTools(server);
  await registerCloudflareTools(server);
  await registerInfisicalTools(server);
  await registerAITools(server);
  await registerNotifyTools(server);
  await registerMiscTools(server);

  // ── Open Source Collection / Knowledge Store
  await registerSourceTools(server);
  await registerKnowledgeTools(server);

  // ── Dynamic Tools (Database-driven)
  await registerDynamicTools(server);

  // ── Memory Circle bridge (Python sidecar, optional — degrades gracefully).
  // registerMemoryTools() starts the sidecar via the adapter's shared
  // promise (parallel with remaining registrations) and falls back to a
  // static tool snapshot if the sidecar isn't ready yet.
  if (memoryAdapter) {
    await registerMemoryTools(server, memoryAdapter);
  }

  // ── Context7 Documentation Adapter
  await registerContext7Adapter(server);

  // ── Intelligence & Diagnostics (Graphify Codebase AST & DevTools Audit)
  await registerIntelligenceTools(server);
  // ── Graphify MCP Proxy (direct pass-through to https://api.graphify.com/mcp)
  await registerGraphifyTools(server);
  // ── DevTools lab backend (#1673 — CDP-backed performance/console/network)
  await registerDevtoolsTools(server);


  // ── Multi-Platform Parity & Drift Sentinel
  await registerParityTools(server);

  // ── Harness CI/CD Orchestration & Verification Adapter
  registerHarnessTools(server);

  // ── Deep Reality Check & Free-Tier Sentinel
  await registerDeepHealthTools(server);

  // ── Agent Rapid Bootstrap
  await registerAgentBootstrapTools(server);

  // ── Hugging Face Tiny Brain + Top AI Detector
  registerTinyBrainTools(server);
  await registerHuggingFaceTools(server);
  registerColabTools(server);

  // ── Additional 3rd-Party Integrations & Core Actions
  await registerIntegrationTools(server);
}
