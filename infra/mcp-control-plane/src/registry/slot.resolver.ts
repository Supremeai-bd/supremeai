/**
 * Runtime Blue-Green ACTIVE/STANDBY slot resolver backed by Cloudflare KV.
 *
 * বাংলা মন্তব্য: `ops/ci/blue_green_rollout.py`-এর `select_standby_and_active()`
 * নিয়ম অনুযায়ী — pointer না থাকলে blue = active, unknown pointer বা KV এররে
 * fail-closed (`unknown`), কখনো অনুমান নয়।
 */
import { buildAccountRegistry, type ProviderAccount } from "./account.registry.js";
import { SLOT_GROUP_KV_KEYS, type SlotGroup, type SlotState } from "./slot.map.js";
export type { SlotState } from "./slot.map.js";

const CACHE_TTL_MS = 60_000;
const CF_API_BASE = "https://api.cloudflare.com/client/v4";

export interface SlotPairSummary {
  group: Exclude<SlotGroup, "standalone">;
  kvKey: string;
  pointerUrl: string | null;
  activeAccountId: string | null;
  standbyAccountId: string | null;
  status: "resolved" | "default_blue" | "unknown";
}

export interface SlotResolutionResult {
  states: Record<string, SlotState>;
  pairs: SlotPairSummary[];
  resolvedAt: string;
}

let _cached: { expiresAt: number; result: SlotResolutionResult } | null = null;

export function clearSlotResolverCache(): void {
  _cached = null;
}

export function normalizeSlotUrl(raw?: string | null): string | null {
  const trimmed = (raw ?? "").trim().replace(/\/+$/, "");
  if (!trimmed) return null;
  try {
    const u = new URL(trimmed);
    return `${u.protocol}//${u.host}${u.pathname}`.replace(/\/+$/, "").toLowerCase();
  } catch {
    return trimmed.toLowerCase();
  }
}

/**
 * Pure deterministic resolver for unit tests and runtime use.
 * `kvPointers` maps `ACTIVE_*_BACKEND` -> raw URL string (or null if missing/404, or undefined if KV read failed).
 */
export function resolveSlotStatesFromPointers(
  accounts: readonly ProviderAccount[],
  kvPointers: Readonly<Record<string, string | null | undefined>>,
): SlotResolutionResult {
  const states: Record<string, SlotState> = {};
  const pairs: SlotPairSummary[] = [];

  for (const acc of accounts) {
    if (acc.slotGroup === "standalone" || acc.slotColor === "standalone") {
      states[acc.id] = "standalone";
    }
  }

  for (const group of ["api", "worker", "mcp"] as const) {
    const kvKey = SLOT_GROUP_KV_KEYS[group];
    const groupAccounts = accounts.filter((a) => a.slotGroup === group);
    const blue = groupAccounts.find((a) => a.slotColor === "blue");
    const green = groupAccounts.find((a) => a.slotColor === "green");
    const rawPointer = kvPointers[kvKey];

    if (!blue || !green) {
      for (const a of groupAccounts) states[a.id] = "unknown";
      pairs.push({ group, kvKey, pointerUrl: null, activeAccountId: null, standbyAccountId: null, status: "unknown" });
      continue;
    }

    // undefined means KV API read failed -> fail-closed unknown
    if (rawPointer === undefined) {
      states[blue.id] = "unknown";
      states[green.id] = "unknown";
      pairs.push({ group, kvKey, pointerUrl: null, activeAccountId: null, standbyAccountId: null, status: "unknown" });
      continue;
    }

    const pointer = normalizeSlotUrl(rawPointer);
    const blueUrl = normalizeSlotUrl(blue.url);
    const greenUrl = normalizeSlotUrl(green.url);

    // Missing pointer (null/empty) = documented initial state: blue (Slot A) is default active
    if (pointer === null) {
      states[blue.id] = "active";
      states[green.id] = "standby";
      pairs.push({
        group,
        kvKey,
        pointerUrl: null,
        activeAccountId: blue.id,
        standbyAccountId: green.id,
        status: "default_blue",
      });
      continue;
    }

    if (blueUrl && pointer === blueUrl) {
      states[blue.id] = "active";
      states[green.id] = "standby";
      pairs.push({
        group,
        kvKey,
        pointerUrl: pointer,
        activeAccountId: blue.id,
        standbyAccountId: green.id,
        status: "resolved",
      });
    } else if (greenUrl && pointer === greenUrl) {
      states[green.id] = "active";
      states[blue.id] = "standby";
      pairs.push({
        group,
        kvKey,
        pointerUrl: pointer,
        activeAccountId: green.id,
        standbyAccountId: blue.id,
        status: "resolved",
      });
    } else {
      // Unknown pointer URL -> fail-closed
      states[blue.id] = "unknown";
      states[green.id] = "unknown";
      pairs.push({
        group,
        kvKey,
        pointerUrl: pointer,
        activeAccountId: null,
        standbyAccountId: null,
        status: "unknown",
      });
    }
  }

  return { states, pairs, resolvedAt: new Date().toISOString() };
}

async function readCloudflareKvValue(
  accountId: string,
  namespaceId: string,
  token: string,
  key: string,
  fetcher: typeof fetch,
): Promise<string | null | undefined> {
  const url = `${CF_API_BASE}/accounts/${encodeURIComponent(accountId)}/storage/kv/namespaces/${encodeURIComponent(namespaceId)}/values/${encodeURIComponent(key)}`;
  try {
    const res = await fetcher(url, {
      headers: { Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(5_000),
    });
    if (res.status === 404) return null;
    if (!res.ok) {
      // বাংলা: tri-state চুক্তি (null=নেই, undefined=অজানা) বহাল — তবে স্ট্যাটাস নীরবে গিলে ফেলা হয় না।
      console.warn(`[slot-resolver] Cloudflare KV read failed with status ${res.status} (treating as unknown)`);
      return undefined;
    }
    const text = (await res.text()).trim();
    return text || null;
  } catch (err) {
    // বাংলা: নেটওয়ার্ক/টাইমআউট ব্যর্থতা — undefined (অজানা) ফেরত, কিন্তু কারণ দৃশ্যমান।
    console.warn('[slot-resolver] Cloudflare KV read failed (treating as unknown):', err);
    return undefined;
  }
}

export async function resolveSlotStates(options?: {
  forceRefresh?: boolean;
  fetcher?: typeof fetch;
}): Promise<SlotResolutionResult> {
  const now = Date.now();
  if (!options?.forceRefresh && _cached && _cached.expiresAt > now) {
    return _cached.result;
  }

  const accounts = buildAccountRegistry();
  const token = (process.env.CLOUDFLARE_API_TOKEN ?? "").trim();
  const accountId = (process.env.CLOUDFLARE_ACCOUNT_ID ?? "").trim();
  const namespaceId = (process.env.CLOUDFLARE_KV_NAMESPACE_ID ?? "").trim();
  const fetcher = options?.fetcher ?? fetch;

  const kvPointers: Record<string, string | null | undefined> = {};
  if (!token || !accountId || !namespaceId) {
    for (const kvKey of Object.values(SLOT_GROUP_KV_KEYS)) {
      kvPointers[kvKey] = undefined;
    }
  } else {
    const entries = await Promise.all(
      Object.values(SLOT_GROUP_KV_KEYS).map(async (kvKey) => [
        kvKey,
        await readCloudflareKvValue(accountId, namespaceId, token, kvKey, fetcher),
      ] as const),
    );
    for (const [k, v] of entries) kvPointers[k] = v;
  }

  const result = resolveSlotStatesFromPointers(accounts, kvPointers);
  _cached = { expiresAt: now + CACHE_TTL_MS, result };
  return result;
}
