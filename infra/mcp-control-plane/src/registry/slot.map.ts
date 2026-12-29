/**
 * Blue-Green slot metadata map (DRY SSOT for MCP Tower).
 *
 * বাংলা মন্তব্য: Cloudflare KV-তে `blue_green_rollout.py` যে `ACTIVE_*_BACKEND`
 * পয়েন্টার লেখে, Tower ঠিক সেই একই key পড়ে ACTIVE বনাম STANDBY নির্ধারণ করে।
 */

export type SlotGroup = "api" | "worker" | "mcp" | "standalone";
export type SlotColor = "blue" | "green" | "standalone";
export type SlotState = "active" | "standby" | "standalone" | "unknown";

export const SLOT_GROUP_KV_KEYS: Readonly<Record<Exclude<SlotGroup, "standalone">, string>> = {
  api: "ACTIVE_API_BACKEND",
  worker: "ACTIVE_WORKER_BACKEND",
  mcp: "ACTIVE_MCP_BACKEND",
};
