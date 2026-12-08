import { jsonEdgeResponse } from "./edgeRuntime";
import type { AdminAuditContext } from "./adminAudit";

type Env = Record<string, string | undefined> | undefined;
const ROOT = "/api/admin/tool-access";
const ID = /^[A-Za-z0-9._:-]{1,64}$/;
const MAX_BODY_BYTES = 16_384;
const PAGE_SIZE = 500;
const MAX_PAGES = 20;

// বাংলা মন্তব্য: Tower-এর loadConfig-এর একই credential pairing; অন্য project-এ primary key নয়।
export function resolveToolAccessConnection(
  env: Env,
): { url: string; key: string } | null {
  const cpUrl = env?.CONTROL_PLANE_SUPABASE_URL?.trim();
  const cpKey = env?.CONTROL_PLANE_SUPABASE_KEY?.trim();
  const url = cpUrl || env?.SUPABASE_URL?.trim();
  const key = cpUrl
    ? cpKey
    : cpKey ||
      env?.SUPABASE_SERVICE_ROLE_KEY?.trim() ||
      env?.SUPABASE_SERVICE_KEY?.trim();
  if (!url || !key) return null;
  try {
    const parsed = new URL(url);
    if (
      parsed.protocol !== "https:" ||
      parsed.username ||
      parsed.password ||
      parsed.search ||
      parsed.hash
    )
      return null;
    return { url: url.replace(/\/+$/, ""), key };
  } catch (err) {
    console.debug('[edge-gateway] tool-access URL validation failed:', err);
    return null;
  }
}

function text(value: unknown, max = 200): value is string {
  return (
    typeof value === "string" &&
    value.trim().length > 0 &&
    value.length <= max &&
    value === value.trim()
  );
}

function priority(value: unknown): boolean {
  return (
    value === undefined ||
    (Number.isInteger(value) && Number(value) >= 0 && Number(value) <= 10_000)
  );
}

function nullableText(value: unknown, max: number): boolean {
  return (
    value === undefined ||
    value === null ||
    (typeof value === "string" && value.length <= max)
  );
}

function policyRow(d: Record<string, unknown>): Record<string, unknown> | null {
  if (
    !["role", "client", "profile"].includes(String(d.scopeType)) ||
    !text(d.scopeValue, 128) ||
    !text(d.toolName, 128) ||
    !/^[a-z0-9_.-]+$/i.test(d.toolName) ||
    !["allow", "deny"].includes(String(d.effect)) ||
    !priority(d.priority)
  )
    return null;
  return {
    scope_type: d.scopeType,
    scope_value: d.scopeValue,
    tool_name: d.toolName,
    effect: d.effect,
    priority: d.priority ?? 100,
  };
}

function capabilityRow(
  d: Record<string, unknown>,
): Record<string, unknown> | null {
  if (
    !["exact", "prefix"].includes(String(d.patternType)) ||
    !text(d.pattern) ||
    !["safe", "restricted"].includes(String(d.access)) ||
    !/^R[0-6]$/.test(String(d.riskLevel)) ||
    !["public", "internal", "secret"].includes(String(d.dataClass)) ||
    !priority(d.priority) ||
    !nullableText(d.requiredScope, 200) ||
    !nullableText(d.description, 500) ||
    (d.approvalRequired !== undefined &&
      typeof d.approvalRequired !== "boolean")
  )
    return null;
  return {
    pattern_type: d.patternType,
    pattern: d.pattern,
    access: d.access,
    risk_level: d.riskLevel,
    data_class: d.dataClass,
    required_scope: d.requiredScope ?? null,
    approval_required: d.approvalRequired ?? false,
    priority: d.priority ?? 100,
    description: d.description ?? null,
  };
}

// বাংলা মন্তব্য: কেবল handleAdminRequest-এর auth guard-এর পরে ডাকা হবে; public Pages-এ logic নয়।
export async function handleAdminToolAccessRoute(
  path: string,
  request: Request,
  env: Env,
  audit: AdminAuditContext,
  fetchImpl: typeof fetch = fetch,
): Promise<Response | null> {
  if (path !== ROOT && !path.startsWith(`${ROOT}/`)) return null;
  const reply = (body: unknown, status = 200) =>
    jsonEdgeResponse(body, status, request, undefined, env);
  const suffix = path.slice(ROOT.length);
  const match = /^\/(policies|capabilities)(?:\/([^/]+))?$/.exec(suffix);
  const overview = suffix === "/overview";
  if (!overview && !match)
    return reply({ error: "Tool-access route not found." }, 404);
  const id = match?.[2];
  const method = request.method;
  if (
    (overview && method !== "GET") ||
    (!overview &&
      !(
        (!id && (method === "GET" || method === "POST")) ||
        (id && method === "DELETE")
      ))
  )
    return reply({ error: "Method not allowed." }, 405);
  if (id && !ID.test(id)) return reply({ error: "Invalid row id." }, 400);
  const cfg = resolveToolAccessConnection(env);
  if (!cfg)
    return reply(
      { error: "Control-plane Supabase credentials not configured." },
      503,
    );

  const rest = async (
    query: string,
    init: RequestInit = {},
  ): Promise<unknown[]> => {
    const res = await fetchImpl(`${cfg.url}/rest/v1/${query}`, {
      ...init,
      headers: {
        apikey: cfg.key,
        Authorization: `Bearer ${cfg.key}`,
        "Content-Type": "application/json",
        Prefer: "resolution=merge-duplicates,return=representation",
      },
      signal: AbortSignal.timeout(8000),
    });
    if (!res.ok) throw new Error("control-plane-request-failed");
    const rows: unknown = await res.json();
    if (!Array.isArray(rows)) throw new Error("control-plane-response-invalid");
    return rows;
  };
  // বাংলা মন্তব্য: PostgREST row limit-এর কারণে overview/count নীরবে অসম্পূর্ণ দেখানো নয়।
  const allRows = async (table: string, columns = "*"): Promise<unknown[]> => {
    const result: unknown[] = [];
    for (let page = 0; page < MAX_PAGES; page++) {
      const rows = await rest(
        `${table}?select=${columns}&order=id.asc&limit=${PAGE_SIZE}&offset=${page * PAGE_SIZE}`,
      );
      result.push(...rows);
      if (rows.length < PAGE_SIZE) return result;
    }
    throw new Error("control-plane-pagination-limit");
  };

  try {
    if (overview) {
      const [policies, capabilities, tools] = await Promise.all([
        allRows("tool_access_policy"),
        allRows("tool_capabilities"),
        allRows("tools_registry", "id,name,risk_level"),
      ]);
      return reply({
        policies,
        capabilities,
        tools,
        counts: {
          policies: policies.length,
          capabilities: capabilities.length,
          tools: tools.length,
        },
        provenance: "control-plane-supabase",
      });
    }
    const resource = match![1];
    const table =
      resource === "policies" ? "tool_access_policy" : "tool_capabilities";
    if (method === "GET") return reply({ [resource]: await allRows(table) });
    if (method === "DELETE") {
      const deleted = await rest(`${table}?id=eq.${encodeURIComponent(id!)}`, {
        method: "DELETE",
      });
      if (deleted.length !== 1) return reply({ error: "Row not found." }, 404);
      audit.details = `tool-access delete ${resource}:${id}`;
      return reply({ success: true, deleted });
    }
    // বাংলা মন্তব্য: streamed body-তেও byte limit; browser payload-এ secret বা actor বিশ্বাস নয়।
    const reader = request.body?.getReader();
    const chunks: Uint8Array[] = [];
    let size = 0;
    if (reader) {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > MAX_BODY_BYTES) {
          await reader.cancel();
          return reply({ error: "Request body too large." }, 413);
        }
        chunks.push(value);
      }
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.length;
    }
    let data: unknown;
    try {
      data = JSON.parse(new TextDecoder().decode(bytes));
    } catch {
      return reply({ error: "Invalid JSON body." }, 400);
    }
    if (!data || typeof data !== "object" || Array.isArray(data))
      return reply({ error: "Invalid request body." }, 400);
    const row =
      resource === "policies"
        ? policyRow(data as Record<string, unknown>)
        : capabilityRow(data as Record<string, unknown>);
    if (!row)
      return reply({ error: "Invalid policy or capability fields." }, 400);
    const conflict =
      resource === "policies"
        ? "scope_type,scope_value,tool_name"
        : "pattern_type,pattern";
    const rows = await rest(`${table}?on_conflict=${conflict}`, {
      method: "POST",
      body: JSON.stringify({ ...row, updated_by: audit.actor }),
    });
    if (rows.length !== 1) throw new Error("control-plane-write-unverified");
    audit.details = `tool-access set ${resource}:${String(row.tool_name ?? row.pattern)}`;
    return reply({
      success: true,
      [resource === "policies" ? "policy" : "capability"]: rows[0],
    });
  } catch {
    // বাংলা মন্তব্য: DB URL/key বা PostgREST internal error ব্রাউজারে পাঠানো নিষিদ্ধ।
    return reply(
      {
        error:
          "Control-plane request failed; refresh and verify before retrying.",
      },
      502,
    );
  }
}
