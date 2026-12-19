/**
 * বাংলা মন্তব্য: প্রাইভেট এজ গেটওয়ের শেয়ার্ড কন্ট্রোল-প্লেন, এজেন্ট টুল এবং ক্যানোনিকাল রিপোজিটরি টাইপস।
 */
/**
 * Centralized Platform Endpoints & Repository Single Source of Truth (SSOT)
 *
 * Keeps Web UI, Express Gateway, Cloudflare Edge Functions, Tauri Desktop, and
 * Android APK aligned on the live Render services and GitHub monorepo topology.
 */

export const DEFAULT_MCP_TOWER_ORIGIN = 'https://supremeai-mcp-tower-live.onrender.com';
// বাংলা মন্তব্য: #1068 ফিক্স — হার্ডকোডেড এজেন্ট কী ফলব্যাক মুছে ক্যানোনিকাল fail-closed টোকেন রেজলভার
export const MCP_TOWER_TOKEN_ENV_KEYS = [
  'SUPREMEAI_TOWER_TOKEN',
  'MCP_TOWER_AGENT_KEY',
  'MCP_AGENT_KEY',
] as const;

export function resolveMcpTowerToken(
  env?: Record<string, string | undefined>
): string | undefined {
  if (!env) return undefined;
  for (const key of MCP_TOWER_TOKEN_ENV_KEYS) {
    const val = env[key]?.trim();
    if (val) return val;
  }
  return undefined;
}

export function resolveMcpTowerAgentKey(
  env?: Record<string, string | undefined>
): string | undefined {
  const val = env?.MCP_TOWER_AGENT_KEY?.trim() || env?.MCP_AGENT_KEY?.trim();
  return val || undefined;
}

export const DEFAULT_BACKEND_ORIGIN = 'https://supremeai-api-ulw0.onrender.com';
export const DEFAULT_PUBLIC_API_PROXY_URL = 'https://supremeai-studio.pages.dev';
export const DEFAULT_WEB_STUDIO_URL = 'https://supremeai-studio.pages.dev';

export const GITHUB_ORG = 'Supremeai-bd';
export const GITHUB_MONOREPO_SLUG = 'Supremeai-bd/supremeai';
export const GITHUB_PUBLIC_REPO_SLUG = 'Supremeai-bd/supremeai-public';
export const GITHUB_LEGACY_FRONTEND_SLUG = 'Supremeai-bd/supremeai-frontend';

export interface ManagedGitHubRepo {
  slug: string;
  shortName: string;
  roleLabel: string;
  visibility: 'private' | 'public';
  url: string;
}

export const MANAGED_GITHUB_REPOS: readonly ManagedGitHubRepo[] = [
  {
    slug: GITHUB_MONOREPO_SLUG,
    shortName: 'supremeai',
    roleLabel: 'Monorepo SSOT',
    visibility: 'private',
    url: `https://github.com/${GITHUB_MONOREPO_SLUG}`,
  },
  {
    slug: GITHUB_PUBLIC_REPO_SLUG,
    shortName: 'supremeai-public',
    roleLabel: 'Public Studio',
    visibility: 'public',
    url: `https://github.com/${GITHUB_PUBLIC_REPO_SLUG}`,
  },
] as const;

export const KNOWN_RENDER_SERVICE_IDS: Record<string, string> = {
  'supremeai-api': 'srv-dbappass728c7396p580',
};

export function resolveMcpRpcCandidates(
  originOrUrl?: string,
  agentKey?: string
): string[] {
  const raw = (originOrUrl || DEFAULT_MCP_TOWER_ORIGIN).trim().replace(/\/+$/, '');
  const cleanAgent = (agentKey || '').trim();

  if (/\/agents\/[^/]+\/mcp$/i.test(raw)) {
    const rootOrigin = raw.replace(/\/agents\/[^/]+\/mcp$/i, '');
    return [raw, `${rootOrigin}/mcp`];
  }
  if (/\/mcp$/i.test(raw)) {
    const rootOrigin = raw.replace(/\/mcp$/i, '');
    return cleanAgent ? [`${rootOrigin}/agents/${cleanAgent}/mcp`, raw] : [raw];
  }
  return cleanAgent ? [`${raw}/agents/${cleanAgent}/mcp`, `${raw}/mcp`] : [`${raw}/mcp`];
}

export function extractMcpOriginFromUrl(url?: string): string {
  const raw = (url || DEFAULT_MCP_TOWER_ORIGIN).trim().replace(/\/+$/, '');
  return raw.replace(/\/agents\/[^/]+\/mcp$/i, '').replace(/\/mcp$/i, '');
}


export interface GroundingSource {
  title: string;
  uri: string;
}

export interface AgentExecutionStep {
  id: string;
  label: string;
  tool: string;
  /** বাংলা (#2165): `queued` = কাজ ক্লায়েন্টের হাতে গেছে, এজ যাচাই করতে পারেনি — কখনো `done` নয়। */
  status: "running" | "done" | "error" | "queued";
  detail?: string;
  durationMs?: number;
}

/**
 * বাংলা মন্তব্য (#2165): সক্ষমতার রসিদ — একটি টুল-কল/অ্যাকশন আসলেই কতদূর গেছে।
 * SSOT: `public-mirror/packages/contracts/agent-capability-receipts.json`।
 */
export type AgentCapabilityLifecycleStage =
  | "requested"
  | "authorized"
  | "executed"
  | "verified"
  | "completed";

export type AgentCapabilityStatus =
  | "queued"
  | "needs_approval"
  | "partial"
  | "failed"
  | "blocked"
  | "completed";

export type AgentCapabilityExecutor = "edge" | "client" | "gateway" | "core";

export interface AgentCapabilityReceipt {
  /** টুল/সক্ষমতার নাম (যেমন `web_browse`, `open_virtual_browser`)। */
  capability: string;
  /** কে চালানোর কথা ছিল। */
  executor: AgentCapabilityExecutor;
  /** জীবনচক্রে সর্বশেষ যে ধাপ পর্যন্ত পৌঁছেছে। */
  stage: AgentCapabilityLifecycleStage;
  status: AgentCapabilityStatus;
  /** ক্লায়েন্ট-ডিসপ্যাচকৃত অ্যাকশনের id (`AgentToolAction.id`)। */
  actionId?: string;
  detail?: string;
}

export interface AgentPendingVerification {
  item: string;
  verifyAt: string;
}

export interface AgentScheduleActionPayload {
  title: string;
  targetUrl: string;
  cadence: "hourly" | "daily" | "weekly" | "custom";
  cronExpression: string;
  instruction: string;
}

export interface AgentDashboardActionPayload {
  action:
    | "toggle_dark_mode"
    | "toggle_light_mode"
    | "open_usage"
    | "open_settings"
    | "open_knowledge"
    | "open_history"
    | "open_admin_health"
    | "open_admin_ai"
    | "open_admin_security"
    | "open_admin_releases"
    | "toggle_voice";
}

export interface AgentOpenBrowserActionPayload { url: string; }
export interface AgentUpdateProjectActionPayload {
  title?: string;
  runtime?: "web" | "react" | "python" | "node" | "php" | "static";
  entryFile?: string;
  files: Array<{ path: string; lang: string; content: string }>;
}
export interface AgentRunTerminalActionPayload { command: string; }
export interface AgentGenerateImageActionPayload {
  prompt: string;
  dataUrl: string;
  mimeType: string;
  aspectRatio: "1:1" | "16:9" | "9:16";
}
export interface AgentSaveMemoryActionPayload {
  content: string;
  kind: "fact" | "preference" | "decision" | "task";
}
export interface AgentInvokeMcpActionPayload {
  serverUrl: string;
  toolName: string;
  argumentsJson: string;
}

export type AgentToolAction =
  | { id: string; type: "create_schedule"; label: string; requiresApproval: true; payload: AgentScheduleActionPayload }
  | { id: string; type: "run_terminal"; label: string; requiresApproval: true; payload: AgentRunTerminalActionPayload }
  | { id: string; type: "invoke_mcp"; label: string; requiresApproval: true; payload: AgentInvokeMcpActionPayload }
  | { id: string; type: "dashboard_action"; label: string; requiresApproval: false; payload: AgentDashboardActionPayload }
  | { id: string; type: "open_browser"; label: string; requiresApproval: false; payload: AgentOpenBrowserActionPayload }
  | { id: string; type: "update_project"; label: string; requiresApproval: false; payload: AgentUpdateProjectActionPayload }
  | { id: string; type: "generate_image"; label: string; requiresApproval: false; payload: AgentGenerateImageActionPayload }
  | { id: string; type: "save_memory"; label: string; requiresApproval: false; payload: AgentSaveMemoryActionPayload };

export interface AgentExecuteResponse {
  /**
   * বাংলা (#2165): `completed` কেবল তখনই, যখন প্রতিটি অনুরোধকৃত সক্ষমতা এজে চলে যাচাই হয়েছে।
   * ক্লায়েন্টের হাতে যাওয়া কাজ `queued`/`partial`; পুরনো `fallback_chat` অক্ষুণ্ণ।
   */
  status:
    | "completed"
    | "needs_approval"
    | "fallback_chat"
    | "queued"
    | "partial"
    | "failed"
    | "blocked";
  answer?: string;
  summary?: string;
  steps?: AgentExecutionStep[];
  actions?: AgentToolAction[];
  groundingSources?: GroundingSource[];
  reason?: string;
  receipts?: AgentCapabilityReceipt[];
  pendingVerification?: AgentPendingVerification[];
}

export type ControlPlaneSafetyMode = 'read-only' | 'dry-run-hitl' | 'operator-override';

export type DataProvenance =
  'live-mcp' | 'live-gateway' | 'live-github' | 'live-render' | 'local-snapshot';

export interface SafetyGateContext {
  dryRun?: boolean;
  approvalToken?: string;
  idempotencyKey?: string;
  actor?: string;
}

export interface TruthMatrixDimension {
  dimension:
    | 'providerHealth'
    | 'serviceHealth'
    | 'releaseIntegrity'
    | 'dependencyHealth'
    | 'schemaParity'
    | 'userJourneyHealth';
  label: string;
  status: 'pass' | 'warn' | 'fail';
  latencyMs: number;
  summary: string;
  evidence: string;
}

export interface DeepDiagnoseReport {
  id: string;
  service: string;
  intent: string;
  releaseGate: 'GO' | 'NO_GO' | 'DEGRADED';
  evidenceHash: string;
  checkedAt: string;
  provenance: DataProvenance;
  truthMatrix: TruthMatrixDimension[];
  summary: string;
}

export interface McpToolDescriptor {
  name: string;
  description: string;
  category:
    'system' | 'memory' | 'bridge' | 'github' | 'qdrant' | 'devtools' | 'compute' | 'notifications';
  readOnlyHint: boolean;
  destructiveHint: boolean;
  inputSchema?: Record<string, unknown>;
}

export interface McpToolExecutionResult {
  toolName: string;
  provenance: DataProvenance;
  latencyMs: number;
  executedAt: string;
  dryRun: boolean;
  output: unknown;
  error?: string;
}

export interface ReleaseVerificationItem {
  id: string;
  serviceName: string;
  runtime: string;
  repo?: string;
  githubBranch: string;
  githubSha: string;
  deployedSha: string;
  shaMatch: boolean;
  renderStatus: 'live' | 'deploying' | 'degraded' | 'suspended' | 'unknown';
  buildMinutesUsed: number;
  buildMinutesLimit: number;
  healthCheckPath: string;
  lastDeployedAt: string;
  provenance: DataProvenance;
}

export interface HarnessPipelineRun {
  id: string;
  pipelineName: string;
  environment: 'Production' | 'Staging' | 'Canary';
  status: 'succeeded' | 'running' | 'failed' | 'waiting-approval';
  commitSha: string;
  triggeredBy: string;
  durationSec: number;
  startedAt: string;
}

export interface HitlTicket {
  id: string;
  actionType:
    'rollback' | 'restart' | 'memory_wipe' | 'policy_change' | 'bridge_merge' | 'secret_rotate';
  service: string;
  requestedBy: string;
  reason: string;
  blastRadius: string;
  riskLevel: 'medium' | 'high' | 'critical';
  status: 'pending' | 'approved' | 'rejected';
  dryRunDiff: string;
  idempotencyKey: string;
  createdAt: string;
}

export interface RemediationStep {
  id: string;
  wave: number;
  title: string;
  tool: string;
  dependsOn: string[];
  approvalRequired: boolean;
  status: 'pending' | 'ready' | 'completed' | 'blocked';
}

export interface RemediationDagPlan {
  planId: string;
  service: string;
  failureLayer: string;
  goal: string;
  dagValid: boolean;
  createdAt: string;
  steps: RemediationStep[];
}

export interface ExecutionPolicyRule {
  id: string;
  name: string;
  scope: 'mcp-allowlist' | 'rate-limit' | 'sandbox' | 'hitl-gate';
  target: string;
  mode: 'enforce' | 'audit-only' | 'disabled';
  description: string;
  updatedAt: string;
}

export interface ActiveTakeoverSession {
  id: string;
  customerEmail: string;
  agentId: string;
  topic: string;
  status: 'autonomous' | 'escalated' | 'human-takeover';
  startedAt: string;
  lastMessagePreview: string;
}

export interface AutoHealerIncident {
  id: string;
  fingerprint: string;
  component: string;
  actionTaken: string;
  circuitState: 'closed' | 'half-open' | 'open';
  recovered: boolean;
  occurredAt: string;
}

export interface MemoryGovernanceEntry {
  id: string;
  tier: 'episodic' | 'semantic' | 'procedural';
  status: 'candidate' | 'trusted' | 'quarantined';
  fact: string;
  verifiedBy?: string;
  source: string;
  createdAt: string;
}

export interface QdrantCollectionStats {
  name: string;
  vectorsCount: number;
  dimensions: number;
  distance: 'Cosine' | 'Dot' | 'Euclid';
  status: 'green' | 'yellow';
}

export interface AstGraphMatch {
  id: string;
  symbol: string;
  modulePath: string;
  kind: 'router' | 'service' | 'model' | 'invariant';
  connections: number;
  summary: string;
}

export interface AstGraphQueryResult {
  matches: AstGraphMatch[];
  provenance: DataProvenance;
  liveOutput?: string;
  liveStatus?: 'ok' | 'unavailable' | 'error';
}

export interface ExternalAgentRecord {
  id: string;
  agentKey: string;
  displayName: string;
  endpointPath: string;
  status: 'online' | 'idle' | 'offline';
  heartbeatAgo: string;
  activeLeases: number;
  trustScope: string;
  capabilities: string[];
}

export interface BridgeWorkOrder {
  issueNumber: number;
  title: string;
  labels: string[];
  status: 'unclaimed' | 'claimed' | 'submitted' | 'approved';
  claimedBy?: string;
  leaseExpiresInMin?: number;
  updatedAt: string;
}

export interface KaggleKernelRun {
  id: string;
  title: string;
  accelerator: 'T4x2' | 'P100' | 'TPU-v3-8';
  status: 'running' | 'completed' | 'queued' | 'failed';
  durationSec: number;
  submittedBy: string;
  submittedAt: string;
}

export interface DevToolsAuditReport {
  id: string;
  url: string;
  lcpMs: number;
  cls: number;
  fcpMs: number;
  consoleErrors: number;
  networkFailures: number;
  verdict: 'healthy' | 'needs-attention' | 'failing';
  auditedAt: string;
  provenance: DataProvenance;
}

export interface CrawlerJob {
  id: string;
  targetUrl: string;
  engine: 'firecrawl' | 'cdp-playwright' | 'microvm-sandbox';
  pagesCrawled: number;
  status: 'completed' | 'running' | 'blocked';
  latencyMs: number;
  ranAt: string;
}

export interface TelegramDispatchRecord {
  id: string;
  commandOrMessage: string;
  direction: 'inbound-command' | 'outbound-alert';
  chatTarget: string;
  delivered: boolean;
  timestamp: string;
}

export interface CronTaskItem {
  id: string;
  name: string;
  schedule: string;
  category: 'keepwarm' | 'parity' | 'memory-gc' | 'dlq-sweep';
  lastStatus: 'ok' | 'warning';
  lastRunAt: string;
  nextRunIn: string;
}

export interface FinOpsMeshService {
  id: string;
  name: string;
  provider: 'Cloudflare' | 'Render' | 'Qdrant' | 'Stripe' | 'Vercel' | 'Infisical';
  status: 'nominal' | 'degraded' | 'unconfigured';
  monthlyBudgetUsd: number;
  currentSpendUsd: number;
  detail: string;
}

// --- Real-Time MCP Resource & Latency Health Monitor Types ---
export type ServiceMetricSource = 'local-runtime' | 'live-http-probe' | 'mcp-tower-sweep';

export interface ServiceResourcePoint {
  ts: string;
  epochMs: number;
  latencyMs: number | null;
  cpuPercent: number | null;
  memoryMb: number | null;
  memoryPercent: number | null;
}

export interface McpServiceHealthMetric {
  id: string;
  name: string;
  displayName: string;
  provider: string;
  category:
    | 'compute'
    | 'gateway'
    | 'database'
    | 'cache'
    | 'edge'
    | 'ai-provider'
    | 'integration'
    | 'runtime';
  source: ServiceMetricSource;
  status: 'healthy' | 'degraded' | 'critical' | 'unreachable';
  rawStatus?: string;
  cpuPercent: number | null;
  memoryMb: number | null;
  memoryPercent: number | null;
  latencyMs: number | null;
  p50LatencyMs: number | null;
  p95LatencyMs: number | null;
  consecutiveFailures: number;
  errorMessage?: string;
  evidenceSummary?: string;
  checkedAt: string;
  history: ServiceResourcePoint[];
}

export interface ProactiveHealthThresholds {
  cpuWarnPct: number;
  cpuCritPct: number;
  memWarnPct: number;
  memCritPct: number;
  latencyWarnMs: number;
  latencyCritMs: number;
}

export interface ProactiveHealthAlert {
  id: string;
  serviceId: string;
  displayName: string;
  metric: 'cpu' | 'memory' | 'latency' | 'availability';
  severity: 'warning' | 'critical';
  valueLabel: string;
  thresholdLabel: string;
  message: string;
  detectedAt: string;
}

export interface HostRuntimeSnapshot {
  hostname: string;
  platform: string;
  nodeVersion: string;
  cpuCores: number;
  cpuPercent: number;
  loadAvg1m: number;
  loadAvg5m: number;
  totalMemMb: number;
  freeMemMb: number;
  systemMemUsedPct: number;
  processRssMb: number;
  processHeapUsedMb: number;
  processHeapTotalMb: number;
  uptimeSec: number;
  sampledAt: string;
}

export interface GatewayTrafficPoint {
  time: string;
  rpm: number;
  avgLatencyMs: number;
  errorRatePct: number;
}

export interface GatewayTrafficSummary {
  rpm: number | null;
  avgLatencyMs: number | null;
  errorRatePercent: number | null;
  totalRequests: number | null;
  history: GatewayTrafficPoint[];
}

export interface McpHealthMonitorSnapshot {
  provenance: DataProvenance;
  collectedAt: string;
  mcpTowerStatus: string;
  sweepCompletions?: number;
  lastTowerSweepAt?: string;
  host: HostRuntimeSnapshot | null;
  thresholds: ProactiveHealthThresholds;
  summary: {
    total: number;
    healthy: number;
    degraded: number;
    critical: number;
    unreachable: number;
    avgLatencyMs: number;
    p95LatencyMs: number | null;
    activeAlertCount: number;
  };
  services: McpServiceHealthMetric[];
  alerts: ProactiveHealthAlert[];
  hostHistory: Array<{
    ts: string;
    cpuPercent: number;
    memoryPercent: number;
    avgLatencyMs: number;
  }>;
}

export interface EcosystemFinding {
  id: string;
  severity: 'critical' | 'warning' | 'healthy';
  surface: string;
  title: string;
  detail: string;
  recommendation: string;
}

export interface EcosystemDiagnosticsReport {
  checkedAt: string;
  mcpEndpoint: string;
  mcpReachable: boolean;
  backendGateway: string;
  ssotConfigPath: string;
  findings: EcosystemFinding[];
  rawStatus?: unknown;
  rawParity?: unknown;
}

