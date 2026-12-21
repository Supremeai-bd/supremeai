import { httpRequest } from "../lib/http.js";
import { getSupabaseConfig, supabaseHeaders } from "../adapters/supabase/index.js";
import type { ExecutionPlan } from "./planner.js";

const TABLE = "tower_execution_plans";
const ACCOUNT_ID = "supabase-primary";

interface PlanRow {
  plan_id: string;
  status: string;
  plan: ExecutionPlan;
  created_at: string;
  updated_at: string;
}

function restUrl(path: string): string {
  const { url } = getSupabaseConfig(ACCOUNT_ID);
  return `${url}/rest/v1/${path}`;
}

function headers(extra?: Record<string, string>): Record<string, string> {
  const { apiKey } = getSupabaseConfig(ACCOUNT_ID);
  return { ...supabaseHeaders(apiKey), ...(extra ?? {}) };
}

async function fetchRows(query: string): Promise<PlanRow[]> {
  try {
    const res = await httpRequest<PlanRow[]>(restUrl(`${TABLE}?${query}`), { headers: headers(), retries: 0 });
    if (!res.ok || !Array.isArray(res.data)) throw new Error("not ok or not an array");
    return res.data;
  } catch {
    throw new Error("Plan store unavailable or invalid");
  }
}

export async function savePlan(plan: ExecutionPlan): Promise<ExecutionPlan> {
  try {
    const res = await httpRequest<PlanRow[]>(restUrl(`${TABLE}?on_conflict=plan_id`), {
      method: "POST",
      headers: headers({ Prefer: "resolution=merge-duplicates,return=representation" }),
      body: [{ plan_id: plan.planId, status: plan.status, plan, updated_at: new Date().toISOString() }],
      retries: 0,
    });
    if (!res.ok || !Array.isArray(res.data) || res.data.length === 0) {
      throw new Error("empty or failed upsert response");
    }
    return res.data[0].plan;
  } catch {
    throw new Error("Plan store write failed");
  }
}

export async function getPlan(planId: string): Promise<ExecutionPlan | null> {
  const rows = await fetchRows(`plan_id=eq.${encodeURIComponent(planId)}&select=plan&limit=1`);
  return rows[0]?.plan ?? null;
}

export async function listPlans(limit = 20): Promise<ExecutionPlan[]> {
  const safeLimit = Math.min(Math.max(1, limit), 100);
  const rows = await fetchRows(`select=plan&order=created_at.desc&limit=${safeLimit}`);
  return rows.map((r) => r.plan);
}

export async function updatePlanStatus(
  planId: string,
  status: ExecutionPlan["status"],
): Promise<ExecutionPlan | null> {
  const existing = await getPlan(planId);
  if (!existing) return null;
  const updated: ExecutionPlan = { ...existing, status };
  try {
    const res = await httpRequest<PlanRow[]>(restUrl(`${TABLE}?plan_id=eq.${encodeURIComponent(planId)}`), {
      method: "PATCH",
      headers: headers({ Prefer: "return=representation" }),
      body: { status, plan: updated, updated_at: new Date().toISOString() },
      retries: 0,
    });
    if (!res.ok || !Array.isArray(res.data) || res.data.length === 0) {
      throw new Error("empty or failed update response");
    }
    return res.data[0].plan;
  } catch {
    throw new Error("Plan store write failed");
  }
}
