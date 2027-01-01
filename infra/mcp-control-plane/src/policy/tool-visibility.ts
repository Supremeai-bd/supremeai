import type { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { ListToolsRequestSchema } from "@modelcontextprotocol/sdk/types.js";
import { z } from "zod";
import { RequestContextStore } from "./auth.context.js";
import { getToolProfilesSync, primeToolProfileCache } from "../dynamic/config-registry.js";
import { resolveDynamicDeniedTools } from "../dynamic/tool-access-policy.js";
import { toolAccessError } from "./mcp-access.js";

/**
 * Tool Exposure Policy — capability registry vs client-visible tool surface.
 *
 * বাংলা মন্তব্য (founder অনুমোদিত নীতি):
 *   "Internal capability count ≠ Client-visible tool count"
 *
 * THE PROBLEM (#tool-exposure): the tower registers ~90 internal tools and the
 * SDK's default tools/list handler shows ALL of them to EVERY caller. The
 * call-path RBAC gate (#695) correctly DENIES most of them at execution time,
 * so anonymous ChatGPT guests see an 85+ tool menu where 81 entries answer
 * "Forbidden: requires agent role or higher". That is a discovery/
 * authorization MISMATCH — UX noise, not a security failure — but it poisons
 * tool-selection for LLM clients and misrepresents the tower's public surface.
 *
 * THE FIX (this file): a DISCOVERY choke point that curates WHAT A CLIENT
 * SEES, composed with — never replacing — the RBAC call gate:
 *
 *   visible(tool) = RBAC-allows-call(tool) AND profile-allows-visibility(tool)
 *
 * Design invariants (all enforced by test_tool_visibility.ts):
 *   1. list ⊆ call: nothing is ever ADVERTISED that the caller could not
 *      execute. The filter composes the SAME toolAccessError() used by the
 *      call wrapper — one RBAC source of truth, drift impossible.
 *   2. Visibility ≠ authorization: a profiled client that addresses a hidden
 *      tool directly still goes through the UNCHANGED RBAC call gate. Profiles
 *      curate prompts; RBAC enforces security. The profile layer can never
 *      become a shadow ACL.
 *   3. Fail-closed everywhere: no RequestContextStore ⇒ empty list. SDK
 *      internals drift ⇒ LOUD warning + degraded-but-STILL-FILTERED fallback.
 *   4. One choke point for every pillar: /sse, /messages, /mcp (stateful) and
 *      /gemini (stateless in-memory pair) ALL serve tools/list through the
 *      same wrapped handler, because all of them run inside a
 *      RequestContextStore that carries the caller's toolProfile.
 *   5. Kill-switch: MCP_DISCOVERY_FILTER=off restores the unfiltered SDK
 *      behavior (rollback = env flip, no redeploy of code).
 *
 * What this file deliberately does NOT do (rejected alternatives, see
 * docs/TOOL-EXPOSURE.md):
 *   - NO mega-tool grouping (github_inspect{operation} breaks per-tool zod
 *     validation and the policy-schema tool→provider→action→R-level SSoT).
 *   - NO parallel YAML metadata layer (a second source of truth re-creates
 *     the drift class #2429 removed — visibility DERIVES from the same
 *     classifyToolCapability the call path uses).
 */

/** Client tool-surface profiles. Absent/undefined profile = full RBAC surface. */
export type ToolProfile = "standard" | "chatgpt" | "readonly" | "catalog";

/**
 * The vendor-neutral curated tool surface: read-mostly, low-noise, high-value tools.
 * Formerly hardcoded as CHATGPT_CURATED_TOOLS, now generalized to STANDARD_CURATED_TOOLS
 * in adherence to SupremeAI's Vendor-Neutral Architecture Invariant.
 * Names are SANITIZED wire names (dots→underscores — the same form
 * `classifyToolCapability` and the SDK's `_registeredTools` use).
 *
 * Curation principles:
 *  - every read/monitoring domain is represented (github/render/supabase/
 *    redis/cloudflare/ai/memory/docs/agents/graphify/devtools);
 *  - secret-class tools (infisical_*, github_list_secrets, render_get_env_vars)
 *    are NEVER listed (they are also RBAC admin-only — invariant 1 holds);
 *  - exactly ONE operational write: notify_telegram (the one sanctioned
 *    outbound channel); agent_review_workflow_execute retired (#3147 —
 *    backend route dead since #2954, PR review now CI-automated);
 *  - autonomy_kill_switch and other destructive actions stay invisible
 *    (and remain RBAC-gated on the call path).
 */
export const STANDARD_CURATED_TOOLS: readonly string[] = [
  // progressive disclosure: reach ALL registered tools from three descriptors
  // instead of paying for the whole list in every request's context.
  "tower_catalog",
  "tower_describe",
  "tower_invoke",
  // unified observability & work hub (S0.4)
  "status",
  "system_deep_health",
  "agent_context_bootstrap",
  // বাংলা (V.8 ghost cleanup 2027-01-02): bridge_work/bridge_submit curated-এ
  // ছিল কিন্তু Tower-এ কোনো MCP registration নেই (শুধু capability pattern +
  // tombstone ইতিহাস) — সরানো হলো; classification pattern-গুলো অপরিবর্তিত।
  // system / observability
  "system_inspect",
  "system_summary",
  "system_health",
  "system_dependencies",
  "health_dashboard",
  // github (read)
  "github_actions_op",
  "github_read_file",
  "github_read_external_file",
  "github_repo_info",
  "github_repo_tree",
  "github_list_prs",
  "github_workflow_runs",
  "github_get_failed_logs",
  // #2295 follow-up: workflow-log reads (agent-readable; cancel stays write-gated)
  "github_list_run_jobs",
  "github_get_job_log",
  // #2312: paged job-log scan (get_job_log_page) — read-tier, same family
  "github_get_job_log_page",
  "github_download_run_logs",
  // 2027-01-01: offload করা public run purge-এর পর তার সংরক্ষিত log artifact পড়তে (read-tier)
  "github_list_artifacts",
  "github_read_artifact",
  "github_search_repos",
  "github_collect_highlights",
  "github_app_list_installations",
  "github_search_code",
  "github_inspect_pr_diff",
  // render (read)
  "render_manage",
  "render_list_services",
  "render_service_health",
  "render_get_logs",
  // database (read)
  "db_inspect",
  "supabase_read_table",
  "supabase_health",
  "supabase_schema_inspect",
  "db_schema_inspect",

  // redis (read)
  "redis_op",
  "redis_ping",
  "redis_read_key",
  "redis_stats",
  // cloudflare (read)
  "cloudflare_manage",
  "cloudflare_worker_status",
  "cloudflare_analytics",

  // বাংলা (V.8 ghost cleanup 2027-01-02): ai_analyze_code/ai_list_providers/
  // ai_available_providers সরানো — AI tools ইচ্ছাকৃতভাবে retired (#643,
  // registerAITools কোনো টুল register করে না; inference agent/Core-এ delegate)।
  // memory / resources / autonomy visibility
  "memory_status",
  "resource_list",
  "autonomy_status",
  // agents (status + guarded workflow execution)
  "agent_status",
  "agent_heartbeat",
  "guardian_evaluate_pr",
  // বাংলা (V.8 ghost cleanup 2027-01-02): bridge onboarding/hardening নামগুলো
  // (bridge_lease_manage … bridge_preflight_validate, work_claim) সরানো —
  // Tower-এ এদের কোনো MCP registration নেই; bridge কাজ HTTP/DB স্তরে চলে।
  // docs
  "docs_query",
  "docs_search",
  "docs_list",
  "docs_fetch",
  // knowledge & graph intelligence (Graphify AST / DevTools)
  "graphify_call",
  "codebase_graph_query",
  "devtools_audit",
  "devtools_console_errors",
  "devtools_network_failures",
  "devtools_performance_trace",
  "system_parity_audit",
  "system_deep_diagnose",
  // vector memory & search
  "qdrant_search",
  "qdrant_collections",
  // live browser (B.1/V.10): view=agent read, action=HITL admin write
  "browser_view",
  "browser_action",
  // the single sanctioned outbound notify channel
  "notify_telegram",
];

/** Backward compatibility alias for legacy scripts and references */
export const CHATGPT_CURATED_TOOLS = STANDARD_CURATED_TOOLS;

/** The mutating tools inside the curated surface (excluded from `readonly`). */
const MUTATING_TOOLS: readonly string[] = [
  "browser_action", // B.1/V.10: HITL browser write — never in readonly profile
  // A router is not read-only: through it the caller can reach ANY tool it is
  // RBAC-authorized for, including destructive ones. Keeping it out of the
  // readonly profile preserves that profile's guarantee.
  "tower_invoke",
  "notify_telegram",
  "bridge_submit",
  "bridge_submit_patch",
  "work_claim",
  // #621: renew posts markers, release flips labels — both are lane writes
  "bridge_work_renew",
  "bridge_work_release",
  "bridge_preflight_validate",
];

/**
 * Masters-only surface: three discovery tools instead of the full descriptor
 * set (the served count is registry-derived — see the tower_catalog
 * description, #2937). Nothing is lost — `tower_catalog` reaches every tool the caller's RBAC
 * allows, `tower_describe` returns the authoritative contract, and
 * `tower_invoke` executes through the target's own governed handler (same
 * zod validation, rate limit, timeout, truncation). Opt-in only, so no
 * existing client's surface changes.
 */
export const CATALOG_PROFILE_TOOLS: readonly string[] = [
  // the three masters
  "tower_catalog",
  "tower_describe",
  "tower_invoke",
  // enough ambient read context that discovery is usable standalone —
  // still 11 descriptors, the catalog-profile floor (see test_tool_visibility).
  "status",
  "system_health",
  "system_summary",
  "agent_context_bootstrap",
  "docs_search",
  "memory_status",
  "resource_list",
  "autonomy_status",
];

export const TOOL_PROFILES: Record<ToolProfile, readonly string[]> = {
  standard: STANDARD_CURATED_TOOLS,
  chatgpt: STANDARD_CURATED_TOOLS, // backward compatibility
  readonly: STANDARD_CURATED_TOOLS.filter((name) => !MUTATING_TOOLS.includes(name)),
  catalog: CATALOG_PROFILE_TOOLS,
};

primeToolProfileCache(TOOL_PROFILES);

export function isValidToolProfile(value: unknown): value is ToolProfile {
  return value === "standard" || value === "chatgpt" || value === "readonly" || value === "catalog";
}

/**
 * Provider → default profile for auto-registered guests (#1767/#2588).
 * Standard curated surface by default for web guests; every other client
 * keeps the full list (its call path stays RBAC-gated as before). Admins can
 * override per client via client.set_profile / PATCH /clients/:id.
 */
const PROVIDER_DEFAULT_PROFILES: Readonly<Record<string, ToolProfile>> = {
  chatgpt: "chatgpt",
};

export function profileForProvider(provider: string | undefined | null): ToolProfile | undefined {
  if (!provider) return undefined;
  return PROVIDER_DEFAULT_PROFILES[provider];
}

function profileForCurrentContext(): ToolProfile | undefined {
  return RequestContextStore.get()?.toolProfile;
}

/**
 * THE single discovery decision function — the composition of the call-path
 * RBAC gate and the client profile. Returns `null` when the CURRENT caller
 * (RequestContextStore) may both SEE and CALL the tool, or a denial reason.
 *
 * Used by attachDiscoveryFilter for tools/list; the call path keeps using
 * plain toolAccessError() (invariant 2: visibility curates, RBAC enforces).
 */
export function toolListAccessError(toolName: string): string | null {
  // Layer 1 — the SAME call-path RBAC gate (#695). If the caller could not
  // execute the tool, it must never appear in their list (list ⊆ call).
  // This guarantees that an `agent` or `viewer` NEVER even sees admin/supremeadmin tools!
  const callDenial = toolAccessError(toolName);
  if (callDenial) return callDenial;

  // Layer 2 — Role-based strict isolation:
  const currentCtx = RequestContextStore.get();
  const currentRole = currentCtx?.role ?? "viewer";
  const isAuthenticated = currentCtx?.authenticated === true;
  if (currentRole === "viewer" && !isAuthenticated) {
    // Unregistered/unauthenticated guests see ZERO tools (zero-trust default)
    return `Forbidden: unregistered clients cannot view or discover tools.`;
  }

  // Layer 3 — the client's exposure profile (absent = full surface).
  const profile = profileForCurrentContext();
  if (!profile) return null;
  const dbProfiles = getToolProfilesSync(TOOL_PROFILES);
  if (!dbProfiles[profile].includes(toolName)) {
    return `Hidden: tool '${toolName}' is not part of the '${profile}' tool surface for this client.`;
  }
  return null;
}

/** Rollback switch: MCP_DISCOVERY_FILTER=off restores the unfiltered SDK list. */
function discoveryFilterDisabled(): boolean {
  return (process.env.MCP_DISCOVERY_FILTER ?? "").trim().toLowerCase() === "off";
}

/**
 * tools/list pagination (MCP spec: optional `params.cursor` → `nextCursor`).
 *
 * WHY this exists: the SDK does not paginate — it always returns the whole
 * (filtered) registry in one payload. As the tower's tool count grows that
 * becomes one oversized tools/list response. This adds spec-compliant paging
 * WITHOUT regressing any existing client:
 *
 *   • Page size defaults to 200 — far above today's ~90-tool surface — so NO
 *     current caller ever sees a truncated list. When `nextCursor` is absent
 *     the response is byte-identical to the pre-pagination behavior, so naive
 *     clients (Claude Desktop, Cursor, Manus) that call tools/list exactly once
 *     keep receiving the complete list.
 *   • Only when a filtered list ever EXCEEDS the page size do we emit
 *     `nextCursor`; a client that follows it (sends `?cursor`) gets the next
 *     page. A client that ignores `nextCursor` still receives the first
 *     `pageSize` tools (which, at the 200 default, is always the full list
 *     today) — capability is never silently hidden.
 *
 * Rollback: MCP_TOOLS_PAGE_SIZE=0 (or a huge value) disables truncation.
 */
function toolsPageSize(): number {
  const raw = (process.env.MCP_TOOLS_PAGE_SIZE ?? "").trim();
  if (raw) {
    const parsed = Number.parseInt(raw, 10);
    if (Number.isInteger(parsed) && parsed > 0) return parsed;
    console.error(`[tool-visibility] invalid MCP_TOOLS_PAGE_SIZE=${JSON.stringify(raw)} — falling back to 200.`);
  }
  return 200;
}

/** Extract an incoming `params.cursor` from a tools/list request, if any. */
function cursorFromRequest(request: unknown): string | undefined {
  const params = (request as { params?: { cursor?: unknown } } | undefined)?.params;
  const cursor = params?.cursor;
  return typeof cursor === "string" && cursor.length > 0 ? cursor : undefined;
}

/** Cursor → non-negative integer offset, clamped into [0, total]. */
function cursorOffset(cursor: string | undefined, total: number): number {
  if (cursor === undefined) return 0;
  const parsed = Number.parseInt(cursor, 10);
  if (!Number.isInteger(parsed) || parsed <= 0) return 0;
  return parsed >= total ? total : parsed;
}

/** Slice a filtered tool list to one page; attach `nextCursor` only if more remain. */
function paginateTools<T extends { name: string }>(
  tools: T[],
  cursor: string | undefined,
): { tools: T[]; nextCursor?: string } {
  const pageSize = toolsPageSize();
  const start = cursorOffset(cursor, tools.length);
  const page = tools.slice(start, start + pageSize);
  const end = start + page.length;
  if (end < tools.length) return { tools: page, nextCursor: String(end) };
  return { tools: page };
}

interface MinimalServer {
  server: {
    setRequestHandler(schema: typeof ListToolsRequestSchema, handler: (request: unknown, extra: unknown) => unknown): void;
    // SDK 1.30.0 internals (verified against the pinned source): the Protocol
    // base class stores handlers in a Map keyed by the request method literal
    // ("tools/list"); setRequestHandler REPLACES by key (last-set-wins).
    _requestHandlers?: Map<string, (request: unknown, extra: unknown) => unknown>;
  };
  // SDK 1.30.0 internals: plain record of pre-built tool entries, keyed by
  // the sanitized wire name; `enabled: false` entries are excluded by the
  // SDK's own list handler.
  _registeredTools?: Record<
    string,
    { description?: string; inputSchema?: unknown; enabled?: boolean } | undefined
  >;
}

type ToolDescriptor = { name: string; inputSchema: Record<string, unknown> };

/**
 * Install the discovery filter on a McpServer instance.
 *
 * Preferred path (zero-drift): CAPTURE the SDK's own tools/list handler and
 * wrap it — descriptor building (name/description/inputSchema/annotations/
 * outputSchema/_meta) stays 100% SDK-owned forever; we only filter the final
 * array by name via toolListAccessError(). Verified against the pinned SDK
 * 1.30.0 source: the handler lives at `_requestHandlers.get("tools/list")`
 * and `setRequestHandler` replaces by method literal.
 *
 * Degraded path A (SDK renamed the handler map): rebuild descriptors from
 * `_registeredTools` with zod-4 native `z.toJSONSchema(..., { io: "input" })`
 * — still filtered, still loud.
 *
 * Degraded path B (even _registeredTools is gone): fail-closed — advertise
 * ONLY the RBAC-passing subset of the public-safe tools, nothing else.
 *
 * In every path the filter reads the RequestContextStore PER REQUEST, so one
 * installation covers /sse, /messages, /mcp and /gemini alike (each pillar
 * runs its sessions inside a context carrying the caller's toolProfile).
 */
export function attachDiscoveryFilter(server: McpServer): void {
  if (discoveryFilterDisabled()) {
    console.error(
      "[tool-visibility] MCP_DISCOVERY_FILTER=off — discovery filter NOT installed; every client sees the full registry (rollback mode).",
    );
    return;
  }
  const minimal = server as unknown as MinimalServer;
  const inner = minimal.server;
  const original = inner._requestHandlers?.get("tools/list");

  if (typeof original === "function") {
    inner.setRequestHandler(ListToolsRequestSchema, async (request, extra) => {
      const result = (await original(request, extra)) as { tools?: Array<{ name: string }>; nextCursor?: string } | undefined;
      if (result && Array.isArray(result.tools)) {
        const staticFiltered = result.tools.filter((tool) => !toolListAccessError(tool.name));
        // বাংলা মন্তব্য (audit F5): ডাইনামিক DB tool-access policy-ও tools/list ফিল্টারে প্রয়োগ করা হলো (list ⊆ call)।
        const ctx = RequestContextStore.get();
        const dynamicDenied = await resolveDynamicDeniedTools(
          ctx?.role,
          ctx?.clientId,
          ctx?.toolProfile,
          staticFiltered.map((t) => t.name),
        );
        const filtered = staticFiltered.filter((tool) => !dynamicDenied.has(tool.name));
        const page = paginateTools(filtered, cursorFromRequest(request));
        result.tools = page.tools;
        if (page.nextCursor !== undefined) result.nextCursor = page.nextCursor;
        else delete result.nextCursor;
      }
      return result;
    });
    return;
  }

  const registered = minimal._registeredTools;
  if (registered && typeof registered === "object") {
    console.error(
      "[tool-visibility] ⚠️ SDK internals drift: could not capture the built-in tools/list handler — using the _registeredTools mirror fallback (STILL FILTERED, but verify the pinned SDK version).",
    );
    inner.setRequestHandler(ListToolsRequestSchema, (request) => {
      const tools: ToolDescriptor[] = [];
      for (const [name, entry] of Object.entries(registered)) {
        if (entry?.enabled === false) continue;
        if (toolListAccessError(name)) continue;
        tools.push({ name, inputSchema: inputSchemaFor(entry?.inputSchema) });
      }
      return paginateTools(tools, cursorFromRequest(request));
    });
    return;
  }

  // Last resort: fail-closed. Advertise only the public-safe tools that the
  // current caller may call (for anonymous guests: the safe tools; for
  // others: whichever safe tools pass RBAC). NEVER the full registry.
  // bridge_guide is static (zero-network) so it stays listed even when the
  // SDK's internals drift — an external agent must always keep the contract.
  console.error(
    "[tool-visibility] ⚠️ SDK internals drift: no tools/list handler AND no _registeredTools — FAIL-CLOSED discovery (public-safe tools only). Update tool-visibility.ts for the new SDK.",
  );
  inner.setRequestHandler(ListToolsRequestSchema, (request) => {
    const failClosedSafe = ["system_summary", "system_health", "agent_status", "agent_heartbeat", "bridge_guide"];
    const tools = failClosedSafe
      .filter((name) => !toolListAccessError(name))
      .map((name) => ({ name, inputSchema: { type: "object" } }));
    return paginateTools(tools, cursorFromRequest(request));
  });
}

/** zod-4 native schema mirroring for the degraded path (best-effort, per tool). */
function inputSchemaFor(schema: unknown): Record<string, unknown> {
  if (!schema) return { type: "object" };
  try {
    const mirrored = z.toJSONSchema(schema as z.ZodType, { io: "input", target: "draft-7" });
    return typeof mirrored === "object" && mirrored !== null ? (mirrored as Record<string, unknown>) : { type: "object" };
  } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
    return { type: "object" };
  }
}
