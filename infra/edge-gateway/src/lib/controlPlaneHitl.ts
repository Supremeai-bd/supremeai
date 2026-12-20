/**
 * বাংলা মন্তব্য: Control Center-এর HITL কিউ — edge-এর নিজের কোনো উৎস নেই; আসল কিউ থাকে gateway-তে
 * (`supremeai-api`, `frontend_compat._pending_hitl`, যা `/api/v1/hitl/*`-ও ব্যবহার করে)। প্রোডাকশনে
 * edge-এর upstream (`SUPREMEAI_BACKEND_URL`) ঠিক এই gateway, তাই এখানে সেখানে forward করা হয়।
 *
 * দুটি জরুরি সুরক্ষা:
 *  1. Shape: gateway রেকর্ড (`action_name`, `severity`, `context`…) UI-র `HitlTicket` নয় — কাঁচা পাঠালে
 *     UI `requestedBy.toLowerCase()`-এ ক্র্যাশ করত। তাই ম্যাপ করা হয়; অজানা মান বানানো হয় না,
 *     "unknown"/"Not reported" লেখা হয়, আর `indeterminate`-এর মতো অবস্থা অপরিবর্তিত থাকে।
 *  2. Dry-run: UI-র safety gate (`dry-run-hitl`) `dryRun:true` পাঠায়, কিন্তু gateway-র resolve
 *     সেটা চেনে না — কাঁচা forward করলে "প্রিভিউ" আসলে approve করে GitHub side effect চালাত।
 *     তাই dry-run এখানেই: টিকিট সত্যি আছে ও pending কি না gateway থেকে যাচাই, কোনো side effect নয়।
 */
import { buildUpstreamForwardHeaders, fetchWithTimeout, jsonEdgeResponse } from './edgeRuntime';
import type { HitlTicket } from './sharedTypes';

const GATEWAY_TIMEOUT_MS = 25_000; // free-plan Render gateway can take a while to wake up
const RESOLVE_PATH = /^hitl\/([^/]+)\/resolve$/;

type GatewayHitlRecord = {
  id?: unknown;
  action_name?: unknown;
  command?: unknown;
  module?: unknown;
  severity?: unknown;
  context?: unknown;
  created_at?: unknown;
  status?: unknown;
};

/** UI-র টিকিট; gateway-র আসল action/status শ্রেণি বানিয়ে-না-বলার জন্য দুটি ফিল্ড string-এ প্রশস্ত। */
export type GatewayHitlTicket = Omit<HitlTicket, 'actionType' | 'status'> & {
  actionType: HitlTicket['actionType'] | string;
  status: HitlTicket['status'] | string;
};

function text(...candidates: unknown[]): string {
  for (const c of candidates) {
    if (typeof c === 'string' && c.trim()) return c.trim();
  }
  return '';
}

/** UI-তে `low` নেই — সবচেয়ে নিচের স্তর `medium`; critical/high অপরিবর্তিত। */
function riskLevel(severity: unknown): HitlTicket['riskLevel'] {
  const s = text(severity).toLowerCase();
  return s === 'critical' || s === 'high' ? s : 'medium';
}

export function toHitlTicket(raw: GatewayHitlRecord): GatewayHitlTicket {
  const ctx = (raw.context && typeof raw.context === 'object' ? raw.context : {}) as Record<string, unknown>;
  const id = text(raw.id);
  return {
    id,
    actionType: text(raw.action_name) || 'unknown',
    service: text(raw.module, ctx.service) || 'unknown',
    requestedBy: text(ctx.requested_by, ctx.requestedBy, ctx.actor) || 'unknown',
    reason: text(ctx.reason, raw.command, raw.action_name),
    blastRadius: text(ctx.blast_radius, ctx.blastRadius) || 'Not reported by the gateway.',
    riskLevel: riskLevel(raw.severity),
    status: text(raw.status) || 'unknown',
    dryRunDiff: text(ctx.dry_run_diff, ctx.dryRunDiff, raw.command),
    idempotencyKey: id,
    createdAt: text(raw.created_at),
  };
}

async function callGateway(
  request: Request,
  upstreamOrigin: string,
  path: string,
  fetchImpl: typeof fetch,
  body?: unknown,
  timeoutMs = GATEWAY_TIMEOUT_MS
): Promise<{ status: number; data: unknown } | null> {
  const headers = buildUpstreamForwardHeaders(request, new URL(request.url));
  headers.set('Accept', 'application/json');
  if (body !== undefined) headers.set('Content-Type', 'application/json');
  try {
    const res = await fetchWithTimeout(
      `${upstreamOrigin}${path}`,
      { method: body === undefined ? 'GET' : 'POST', headers, body: body === undefined ? undefined : JSON.stringify(body) },
      timeoutMs,
      fetchImpl
    );
    return { status: res.status, data: await res.json().catch(() => null) };
  } catch (err) {
    // অডিট ২০২৬-১২-০৯ (নাইটলি silent-error গেট): এই `catch` নীরব ছিল — গেটওয়ে
    // টাইমআউট/DNS/সংযোগ-ব্যর্থতায় caller শুধু "did not answer" 502 পেত,
    // কারণটুকু কোথাও থাকত না। ২৫s টাইমআউটের পর কেন ব্যর্থ হলো তা ছাড়া
    // ডিবাগ করা অসম্ভব; তাই অন্তত এক লাইন লগ (adminAudit.ts-এর মতো প্যাটার্ন)।
    console.error(
      `[control-plane-hitl] upstream call failed (${path}):`,
      err instanceof Error ? err.message : err,
    );
    return null;
  }
}

function upstreamFailure(request: Request, what: string, result: { status: number; data: unknown } | null): Response {
  if (!result) return jsonEdgeResponse({ error: `${what}: the gateway did not answer.` }, 502, request);
  const detail = (result.data as { detail?: unknown; error?: unknown } | null) ?? {};
  const reason = text(detail.detail, detail.error);
  return jsonEdgeResponse(
    { error: `${what}: the gateway answered HTTP ${result.status}${reason ? ` (${reason})` : ''}.` },
    result.status >= 400 && result.status < 600 ? result.status : 502,
    request
  );
}

async function fetchTickets(
  request: Request,
  upstreamOrigin: string,
  fetchImpl: typeof fetch
): Promise<{ tickets: GatewayHitlTicket[] } | Response> {
  const result = await callGateway(request, upstreamOrigin, '/api/admin/control-plane/hitl', fetchImpl);
  const items = (result?.data as { tickets?: unknown; items?: unknown } | null)?.tickets;
  if (!result || result.status !== 200 || !Array.isArray(items)) {
    return upstreamFailure(request, 'HITL queue unavailable', result && result.status === 200 ? { ...result, status: 502 } : result);
  }
  return { tickets: items.filter((r) => r && typeof r === 'object').map((r) => toHitlTicket(r as GatewayHitlRecord)) };
}

/**
 * Overview-র জন্য আসল pending সংখ্যা; gateway না পেলে `null` (অজানা) — আগের মতো জাল `0` ("সব পরিষ্কার") নয়।
 * Overview নিজেও service mesh probe করে, তাই এখানে ছোট timeout।
 */
export async function countPendingHitl(
  request: Request,
  upstreamOrigin: string,
  fetchImpl: typeof fetch,
  timeoutMs = 8_000
): Promise<number | null> {
  const result = await callGateway(request, upstreamOrigin, '/api/admin/control-plane/hitl', fetchImpl, undefined, timeoutMs);
  const items = (result?.data as { tickets?: unknown } | null)?.tickets;
  if (!result || result.status !== 200 || !Array.isArray(items)) return null;
  return items.filter((r) => r && typeof r === 'object' && toHitlTicket(r as GatewayHitlRecord).status === 'pending').length;
}

/** `hitl` (GET) বা `hitl/{id}/resolve` (POST) না হলে `null` — তখন কলার নিজের সৎ-501 দেয়। */
export async function handleHitlViaGateway(
  request: Request,
  sub: string,
  upstreamOrigin: string,
  fetchImpl: typeof fetch
): Promise<Response | null> {
  if (sub === 'hitl' && request.method === 'GET') {
    const listed = await fetchTickets(request, upstreamOrigin, fetchImpl);
    if (listed instanceof Response) return listed;
    // plans/policies/takeovers/healerIncidents-এর কোনো উৎস নেই — খালি তালিকা বানানো হয় না, বাদ রাখা হয়।
    return jsonEdgeResponse({ tickets: listed.tickets, provenance: 'live-gateway' }, 200, request);
  }

  const match = RESOLVE_PATH.exec(sub);
  if (!match || request.method !== 'POST') return null;
  const id = decodeURIComponent(match[1]);
  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const decision = body?.decision;
  if (decision !== 'approved' && decision !== 'rejected') {
    return jsonEdgeResponse({ error: 'Explicit approved or rejected decision required.' }, 400, request);
  }

  if (body?.dryRun) {
    const listed = await fetchTickets(request, upstreamOrigin, fetchImpl);
    if (listed instanceof Response) return listed;
    const ticket = listed.tickets.find((t) => t.id === id);
    if (!ticket) return jsonEdgeResponse({ error: `HITL ticket ${id} not found.` }, 404, request);
    if (ticket.status !== 'pending') {
      return jsonEdgeResponse({ error: `HITL ticket ${id} is ${ticket.status}, not pending.` }, 409, request);
    }
    return jsonEdgeResponse(
      { success: true, dryRun: true, message: `Dry-run: ticket ${id} is pending and would be ${decision}. Nothing was executed.` },
      200,
      request
    );
  }

  const path = `/api/admin/control-plane/hitl/${encodeURIComponent(id)}/resolve`;
  const result = await callGateway(request, upstreamOrigin, path, fetchImpl, { decision, reason: body?.reason });
  if (!result || result.status !== 200) return upstreamFailure(request, `Resolving HITL ticket ${id} failed`, result);
  const data = (result.data && typeof result.data === 'object' ? result.data : {}) as Record<string, unknown>;
  return jsonEdgeResponse({ ...data, success: true, dryRun: false }, 200, request);
}
