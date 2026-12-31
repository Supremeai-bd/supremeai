import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { isIP } from "node:net";
import { collectConsoleErrors, collectNetworkFailures } from "../adapters/devtools/audit.js";
import type { ConsoleEntry } from "../adapters/devtools/audit.js";
import type { NetworkFailure } from "../adapters/devtools/cdp.js";

const execFileAsync = promisify(execFile);
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "../../../..");

function assertSafeAuditUrl(raw: string): URL {
  const parsed = new URL(raw);
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") throw new Error("Only HTTP(S) audit targets are allowed");
  const hostname = parsed.hostname.toLowerCase();
  if (hostname === "localhost" || hostname.endsWith(".local") || hostname === "127.0.0.1" || hostname === "::1" || (isIP(hostname) === 4 && hostname.startsWith("10.")) || (isIP(hostname) === 4 && hostname.startsWith("192.168."))) {
    throw new Error("Private or loopback audit targets are not allowed");
  }
  return parsed;
}

interface GraphNode {
  id: string;
  label?: string;
  source_file?: string;
  source_location?: string;
  community?: number;
  _callable?: boolean;
  [key: string]: unknown;
}

interface GraphLink {
  source: string;
  target: string;
  relation?: string;
  confidence?: string;
  source_file?: string;
  source_location?: string;
  [key: string]: unknown;
}

interface GraphData {
  nodes?: GraphNode[];
  links?: GraphLink[];
  edges?: GraphLink[];
}

function findGraphJson(): string | null {
  // 2026-11-24 fix: repo-root ``graph.json`` added — এটাই
  // ops/ci/sync_graph_to_memory.py-এর canonical OUT (CI/nightly sync
  // এখানেই লেখে)। আগে এই ক্যান্ডিডেট ছিল না, তাই CI-sync চললেও Tower-এর
  // codebase_graph_query প্রতিবার "graph not found" দিত (dead end)।
  const candidatePaths = [
    path.join(REPO_ROOT, "graph.json"),
    path.join(REPO_ROOT, ".cache", "graphify-full", "graphify-out", "graph.json"),
    path.join(REPO_ROOT, ".cache", "graphify", "studio", "graphify-out", "graph.json"),
    path.join(REPO_ROOT, "graphify-out", "graph.json"),
    // Container fix (2026-12-27 audit): in the Render image REPO_ROOT
    // resolves to "/" (dist/tools/../../../..), while the baked graph lives
    // at cwd (/app/graph.json, see Dockerfile). Without these the deployed
    // Tower reported "graph not found" despite CI generating the artifact.
    path.join(process.cwd(), "graph.json"),
    path.join(process.cwd(), "docs", "generated", "graph.json"),
  ];
  for (const p of candidatePaths) {
    if (fs.existsSync(p)) return p;
  }
  return null;
}

/**
 * SupremeAI Intelligence & Diagnostics Tools.
 * Exposes:
 *  1. codebase_graph_query — deterministic AST knowledge graph search (Graphify).
 *  2. devtools_audit — browser diagnostic audit for web targets (Playwright/HTTP).
 */
export async function registerIntelligenceTools(server: McpServer): Promise<void> {
  // ── 1. Codebase Graph Query (Graphify AST Engine)
  server.tool(
    "codebase_graph_query",
    "Search SupremeAI's AST knowledge graph across the federation repositories (Graphify). Returns matched symbols, classes, functions, line numbers, and connected caller/callee relations without LLM hallucination.",
    {
      query: z.string().describe("Symbol, function name, class, endpoint route, or file to search, e.g. 'studio_auth_login' or 'GuestChat'"),
      limit: z.number().int().min(1).max(50).optional().describe("Maximum matched nodes to return (default: 15)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ query, limit }) => {
      try {
        const graphPath = findGraphJson();
        if (!graphPath) {
          return {
            content: [
              {
                type: "text",
                text: JSON.stringify(
                  {
                    status: "unavailable",
                    error: "Code intelligence unavailable or stale: graph.json not found.",
                    recommendation: "Run 'python ops/ci/sync_graph_to_memory.py' or 'graphify extract .' to generate deterministic AST knowledge graph.",
                    remediationCommand: "python ops/ci/sync_graph_to_memory.py",
                  },
                  null,
                  2
                ),
              },
            ],
          };
        }

        const raw = fs.readFileSync(graphPath, "utf-8");
        const graph: GraphData = JSON.parse(raw);
        const qLower = query.toLowerCase();

        const allNodes = graph.nodes || [];
        const matchedNodes: GraphNode[] = [];
        for (const n of allNodes) {
          const lbl = String(n.label || "").toLowerCase();
          const nid = String(n.id || "").toLowerCase();
          const src = String(n.source_file || "").toLowerCase();
          if (lbl.includes(qLower) || nid.includes(qLower) || src.includes(qLower)) {
            matchedNodes.push(n);
          }
        }

        const maxNodes = limit ?? 15;
        const slicedNodes = matchedNodes.slice(0, maxNodes);
        const matchedIds = new Set(slicedNodes.map((n) => n.id));

        const allLinks = graph.links || graph.edges || [];
        const connectedLinks: GraphLink[] = [];
        for (const l of allLinks) {
          if (matchedIds.has(l.source) || matchedIds.has(l.target)) {
            connectedLinks.push(l);
            if (connectedLinks.length >= 30) break;
          }
        }

        const result = {
          query,
          graphSource: path.relative(REPO_ROOT, graphPath),
          totalMatches: matchedNodes.length,
          returnedNodes: slicedNodes.length,
          nodes: slicedNodes.map((n) => ({
            id: n.id,
            label: n.label,
            source_file: n.source_file,
            source_location: n.source_location,
            community: n.community,
            callable: n._callable ?? false,
          })),
          connections: connectedLinks.map((l) => ({
            source: l.source,
            target: l.target,
            relation: l.relation || "relates_to",
            location: l.source_file ? `${l.source_file}:${l.source_location || ""}` : undefined,
          })),
        };

        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  // ── 2. DevTools Audit Tool (Browser Diagnostics Engine)
  // Browser path order: skill audit.mjs (guest only) → CDP collectors
  // (collectConsoleErrors + collectNetworkFailures, same zero-dep engine as
  // devtools.* tools) → HTTP diagnostics fallback. The CDP middle path is
  // what keeps the audit honest in deployments where the skill scripts or
  // their Playwright deps are absent (previously every such audit degraded
  // to http-diagnostic-fallback with verdict INCOMPLETE — audit §2.2).
  // authProfile (audit §2.3): unknown values are rejected by the zod enum;
  // user/admin run ONLY through the CDP path (skill audit.mjs cannot inject
  // auth), and if the server-side audit token is not configured the result
  // says so (requestedAuthProfile + authBlockReason, verdict INCOMPLETE)
  // instead of silently auditing as guest.
  server.tool(
    "devtools_audit",
    "Audit a target web page (frontend, landing, or customer URL). Collects console errors, failing network requests, HTTP status and security headers; accessibility via the skill path when available. mode is browser-skill, browser-cdp, or http-diagnostic-fallback (INCOMPLETE) when no browser path can run. authProfile=user|admin injects the server-side audit token on allowlisted SupremeAI Studio origins (fail-closed; unknown profiles rejected).",
    {
      url: z.string().url().describe("Target URL to audit, e.g. 'https://example.com'"),
      device: z.enum(["desktop", "mobile"]).optional().describe("Device viewport profile (default: desktop; CDP path uses desktop)"),
      authProfile: z
        .enum(["guest", "user", "admin"])
        .optional()
        .default("guest")
        .describe("Server-side session profile (default guest). user/admin only on allowlisted Studio origins; fail-closed if the audit token is not configured — never silently downgraded to guest."),
      waitMs: z
        .number()
        .int()
        .min(250)
        .max(30000)
        .optional()
        .describe("Observation window for the CDP browser path (default 4000ms)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ url, device, authProfile, waitMs }) => {
      try {
        const safeUrl = assertSafeAuditUrl(url);
        const profile = authProfile ?? "guest";
        // বাংলা মন্তব্য (#3147, লাইভ-অডিট Fix 6): আগে এই হ্যান্ডলারের ফেজগুলো
        // (skill 20s + CDP 45s + HTTP 20s ≈ 85s) governance timeout
        // (MCP_TOOL_TIMEOUT_MS, ডিফল্ট 30s)-এর চেয়ে বড় ছিল — ফলে বড় dák সবসময়
        // 30s-এ abort হতো। এখন টাইম-বাজেট: মোট 27s (টাইমআউটের চেয়ে কম), প্রতি ফেজ
        // শুরুর আগে বাকি সময় যাচাই — সময় শেষ হলে পরের ফেজ স্কিপ হয়ে সরাসরি দ্রুততম
        // পথে (HTTP fallback) নামে; আর অসম্পূর্ণতা fallbackReason-এ সৎভাবে জানানো হয়।
        const auditStart = Date.now();
        const AUDIT_TOTAL_BUDGET_MS = 27_000;
        const remainingMs = (): number => AUDIT_TOTAL_BUDGET_MS - (Date.now() - auditStart);
        let auditFallbackReason: string | undefined;
        const auditScript = path.join(REPO_ROOT, ".agents", "skills", "devtools-audit", "scripts", "audit.mjs");
        const reportScript = path.join(REPO_ROOT, ".agents", "skills", "devtools-audit", "scripts", "build_report.py");

        // Skill-script browser path — guest only (audit.mjs has no auth injection).
        if (profile === "guest" && fs.existsSync(auditScript) && fs.existsSync(reportScript) && remainingMs() > 8_000) {
          const tempOutDir = path.join(REPO_ROOT, ".cache", "audit-temp");
          fs.mkdirSync(tempOutDir, { recursive: true });
          const rawPath = path.join(tempOutDir, "temp_audit.raw.json");

          try {
            await execFileAsync("node", [
              auditScript,
              safeUrl.toString(),
              "--out",
              rawPath,
              "--device",
              device || "desktop",
              "--timeout",
              "20000",
            ]);

            await execFileAsync("python", [
              reportScript,
              rawPath,
              "--out-dir",
              tempOutDir,
              "--label",
              safeUrl.hostname,
            ]);

            const reportJsonPath = path.join(tempOutDir, "report.json");
            if (fs.existsSync(reportJsonPath)) {
              const report = JSON.parse(fs.readFileSync(reportJsonPath, "utf-8"));
              // বাংলা মন্তব্য (#3147): skill report-এর আকৃতি যাচাই — লাইভ অডিটে
              // দেখা গিয়েছিল গার্বেজ report (যেমন {"raw": ": keepalive"}) unvalidated
              // ফিরে আসত verdict/counts ছাড়াই। এখন ন্যূনতম চুক্তি (verdict ফিল্ড)
              // না মিললে skill-ফল নয়, fallbackReason সহ CDP/HTTP পথে নামে।
              if (report && typeof report === "object" && typeof report.verdict !== "undefined") {
                return {
                  content: [
                    {
                      type: "text",
                      text: JSON.stringify(
                        {
                          target: safeUrl.toString(),
                          device: device || "desktop",
                          mode: "browser-skill",
                          authProfile: profile,
                          verdict: report.verdict,
                          counts: report.counts,
                          metrics: report.metrics,
                          findingsTop: (report.findings || []).slice(0, 5),
                        },
                        null,
                        2
                      ),
                    },
                  ],
                };
              }
              auditFallbackReason = `browser-skill report failed shape validation (no verdict field); report keys: ${Object.keys(report ?? {}).join(",") || "none"}`;
            }
          } catch (auditErr) {
            // bridge-20261027-tower-self-capability (#1329): the silent catch
            // made fallback audits indistinguishable from real ones. Capture
            // the reason and carry it into the fallback result below.
            auditFallbackReason = `browser audit execution failed: ${(auditErr as Error)?.message ?? String(auditErr)}`;
            // Fall through to CDP collectors, then HTTP diagnostics.
          }
        } else if (profile !== "guest") {
          auditFallbackReason = "skill audit path skipped for authenticated profile; using CDP collectors";
        } else if (!auditFallbackReason && remainingMs() <= 8_000) {
          auditFallbackReason = `skill audit path skipped: remaining time budget ${remainingMs()}ms is too small for a full browser-skill run`;
        }

        // CDP browser path — zero-dep collectors (work wherever headless
        // Chrome is present, unlike the skill scripts' Playwright deps).
        // বাংলা মন্তব্য (#3147): CDP বাজেট আগে 45s হার্ডকোড ছিল — মোট বাজেটের মধ্যে
        // না থাকলে ফেজটা এড়িয়ে যায়; থাকলে অবশিষ্ট সময়ের মধ্যেই সীমাবদ্ধ।
        const cdpBudgetMs = Math.max(0, Math.min(45000, remainingMs() - 2_000));
        if (cdpBudgetMs < 5_000) {
          auditFallbackReason = [auditFallbackReason, `CDP collectors skipped: remaining time budget ${remainingMs()}ms too small`].filter(Boolean).join("; ");
        }
        const [consoleRes, networkRes] = cdpBudgetMs >= 5_000
          ? await Promise.all([
              collectConsoleErrors(safeUrl.toString(), waitMs, cdpBudgetMs, undefined, profile),
              collectNetworkFailures(safeUrl.toString(), waitMs, undefined, cdpBudgetMs, undefined, profile),
            ])
          : [
              { ok: false, available: false, reason: "skipped: time budget exhausted" },
              { ok: false, available: false, reason: "skipped: time budget exhausted" },
            ] as [{ ok: false; available: false; reason: string }, { ok: false; available: false; reason: string }];
        if (consoleRes.ok || networkRes.ok) {
          const consoleData = consoleRes.ok ? (consoleRes.data as ConsoleEntry[]) : [];
          const networkData = networkRes.ok ? (networkRes.data as NetworkFailure[]) : [];
          const collectorErrors: Record<string, string> = {};
          if (!consoleRes.ok) collectorErrors.console = consoleRes.reason;
          if (!networkRes.ok) collectorErrors.network = networkRes.reason;
          const effectiveProfile =
            (consoleRes.ok ? consoleRes.meta.authProfile : undefined) ??
            (networkRes.ok ? networkRes.meta.authProfile : undefined) ??
            profile;
          const failCount = consoleData.length + networkData.length;
          return {
            content: [
              {
                type: "text",
                text: JSON.stringify(
                  {
                    target: safeUrl.toString(),
                    device: device || "desktop",
                    mode: "browser-cdp",
                    degraded: false,
                    authProfile: effectiveProfile,
                    ...(profile !== "guest" ? { requestedAuthProfile: profile } : {}),
                    verdict: failCount > 0 ? "FAIL" : "PASS",
                    counts: { consoleErrors: consoleData.length, networkFailures: networkData.length },
                    findingsTop: {
                      console: consoleData.slice(0, 5),
                      network: networkData.slice(0, 5),
                    },
                    ...(Object.keys(collectorErrors).length ? { collectorErrors } : {}),
                    ...(auditFallbackReason ? { fallbackReason: auditFallbackReason } : {}),
                  },
                  null,
                  2
                ),
              },
            ],
          };
        }

        // CDP unavailable too — record why before the HTTP fallback. When an
        // authenticated profile was requested this is the fail-closed signal:
        // the HTTP checks below run as guest and MUST say so (§2.3).
        const authBlockReason =
          profile !== "guest"
            ? `authenticated audit unavailable: ${!consoleRes.ok ? consoleRes.reason : ""}${!consoleRes.ok && !networkRes.ok ? "; " : ""}${!networkRes.ok ? networkRes.reason : ""}`.trim()
            : undefined;
        auditFallbackReason = [
          auditFallbackReason,
          authBlockReason,
          `CDP collectors unavailable: console=${!consoleRes.ok ? consoleRes.reason : "ok"} network=${!networkRes.ok ? networkRes.reason : "ok"}`,
        ]
          .filter(Boolean)
          .join("; ");

        // Fast HTTP diagnostics fallback (guaranteed offline/minimal mode)
        const start = Date.now();
        const resp = await fetch(safeUrl, { headers: { "User-Agent": "SupremeAI-DevTools-Audit/1.0" }, signal: AbortSignal.timeout(20_000) });
        const latencyMs = Date.now() - start;
        const headers = Object.fromEntries(resp.headers.entries());

        const secHeaders = {
          strictTransportSecurity: !!headers["strict-transport-security"],
          contentSecurityPolicy: !!headers["content-security-policy"],
          xFrameOptions: !!headers["x-frame-options"],
          xContentTypeOptions: !!headers["x-content-type-options"],
        };

        const result = {
          target: url,
          mode: "http-diagnostic-fallback",
          degraded: true,
          fallbackReason: auditFallbackReason ?? "browser audit path unavailable — only HTTP-level checks ran",
          requestedAuthProfile: profile,
          ...(profile !== "guest" ? { authApplied: false, authBlockReason } : {}),
          status: resp.status,
          latencyMs,
          securityHeaders: secHeaders,
          // (#1329): never claim PASS from fallback mode — no console errors,
          // no failed requests, no a11y checks actually ran.
          verdict: resp.ok ? "INCOMPLETE" : "FAIL",
          summary: `HTTP ${resp.status} received in ${latencyMs}ms. HSTS: ${secHeaders.strictTransportSecurity ? "OK" : "MISSING"}, CSP: ${secHeaders.contentSecurityPolicy ? "OK" : "MISSING"}. Browser-level checks did NOT run${auditFallbackReason ? `: ${auditFallbackReason}` : ""}.`,
        };

        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Audit error: ${(err as Error).message}` }] };
      }
    }
  );
}
