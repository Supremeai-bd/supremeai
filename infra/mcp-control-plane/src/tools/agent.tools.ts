import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

import { RequestContextStore } from "../policy/auth.context.js";
import { redactSecretsInText } from "../lib/masking.js";
import {
  deriveLeaseAction,
  listHeartbeats,
  recordHeartbeat,
  validateSlot,
} from "../registry/agent_heartbeat.js";
import { listWorkforce } from "../registry/mcp_presence.js";

/**
 * Agent slot heartbeat tools (issue #1402, #1787).
 *
 * Every agent tool that is already MCP-connected can announce it is alive
 * with a single `agent_heartbeat` call — no new HTTP client, no curl timer.
 * The dashboard (`/api/agents` on the Z.ai preview) and `agent_status` both
 * read the same Redis account, so pings show up in real time.
 *
 * Slot ids are self-declared agent identities (the YAML slot registry was retired).
 * A tool MUST only ping its own assigned slot; pings are attributed with the
 * authenticated client id for auditability.
 *
 * AUDIT-FIX (#1787): আগে দুটো tool-ই `if (!context?.authenticated)` দিয়ে
 * public_viewer / no-auth guest clients কে reject করত — যার ফলে #1767-এ
 * auto-register হওয়া guest clients কখনো agent list-এ দেখা যেত না। এখন
 * দুটো tool-ই public_viewer সহ সব role কে allow করে (read-only হলেও)।
 */
export async function registerAgentTools(server: McpServer): Promise<void> {
  server.tool(
    "agent_heartbeat",
    "Announce that an agent tool is alive for its assigned slot (agent-N). Ping every 45s while running; the dashboard shows the slot as 🟢 online within 90s of the last ping. Lease policy (Q5): the response carries lease.action — claim (new slot), heartbeat (regular ping), lease_renew (same-owner ping on a stale/expired slot: bounded self-service renewal, slot back to online) or takeover (a different client pinging an expired slot; loud, audited). Lease view is L1-cache-backed (≤5s stale) and adds no Redis commands to the write path.",
    {
      slot: z
        .string()
        .regex(
          /^(agent|z\.ai|claude|chatgpt|cursor|gemini|copilot)-\d+$/,
          'slot must match "<type>-N" (e.g. "agent-4", "z.ai-1", "claude-2")'
        )
        .describe("Agent slot id: agent type + number (Rule #19)"),
      agentId: z
        .string()
        .min(1)
        .max(64)
        .optional()
        .describe("Human-readable tool label, e.g. 'Cline' (defaults to slot id)"),
    },
    { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
    async ({ slot, agentId }) => {
      try {
        const context = RequestContextStore.get();
        // AUDIT-FIX (#1787 Gap 2): আগে শুধু `if (!context?.authenticated)`
        // দিয়ে public_viewer / no-auth guest clients reject করা হতো। এখন
        // public_viewer-ও তাদের নিজস্ব slot-এ heartbeat পাঠাতে পারবে —
        // কারণ validateSlot() শুধু slot format check করে, RBAC নয়।
        // clientId fallback: authenticated না হলে guest client id ব্যবহার।
        if (!context) {
          return {
            isError: true,
            content: [
              { type: "text", text: "Request context required to ping a heartbeat" },
            ],
          };
        }
        const slotError = validateSlot(slot);
        if (slotError) {
          return { isError: true, content: [{ type: "text", text: slotError }] };
        }
        // Q5 (lease-audit, tool-layer): আগের রেকর্ড L1-cached listing থেকে —
        // write-path সম্পূর্ণ read-free থাকে (hash-first + AC2 debounce চুক্তি)।
        // cache ঠান্ডা হলেও ≤1 HGETALL/account, ৫s পুরনো হলে শূন্য; ব্যর্থ হলে
        // lease undefined (সৎ-অজ্ঞতা — লেখা কখনো ব্লক হয় না)।
        const previous = await listHeartbeats()
          .then((l) => l.slots.find((s) => s.slot === slot) ?? null)
          .catch(() => null);
        const lease = deriveLeaseAction(previous, context.clientId);
        const result = await recordHeartbeat({
          slot,
          agentId,
          source: "mcp-tower",
          // AUDIT-FIX (#1787): public_viewer হলেও clientId থাকবে (#1767 auto-register
          // দেয়), fallback শুধু অতিরিক্ত সতর্কতা।
          clientId: context.clientId ?? `guest:${slot}`,
        });
        return {
          content: [{ type: "text", text: JSON.stringify({ ...result, lease }, null, 2) }],
        };
      } catch (err) {
        // বাংলা (CodeQL js/clear-text-logging): tainted err-এর property read
        // log-এ যাবে না — static tag; agent-facing text ও masking দিয়ে যায়।
        console.error("[agent-tools] tool execution failed");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${redactSecretsInText((err as Error).message)}` }],
        };
      }
    }
  );

  server.tool(
    "agent_status",
    "List live agent-slot heartbeats with derived real-time state: online (≤90s), stale (>90s, key alive), expired (no runtime signal, visible for 24h archive grace). Expired slots beyond the grace are reaped from the registry and returned once under `archived` (#1641).",
    {},
    { readOnlyHint: false, destructiveHint: false },
    async () => {
      try {
        const context = RequestContextStore.get();
        // AUDIT-FIX (#1787 Gap 1): আগে `if (!context?.authenticated)` দিয়ে
        // public_viewer / no-auth guests reject করা হতো। এখন শুধু context
        // থাকলেই যথেষ্ট — agent_status read-only, কোনো sensitive metadata
        // ফাঁস করে না (শুধু slot name + last-seen + derived state)।
        if (!context) {
          return {
            isError: true,
            content: [
              { type: "text", text: "Request context required to read agent status" },
            ],
          };
        }
        // #3297: agent_status এখন unified workforce ভিউ — autonomous builder
        // (heartbeat) + interactive assistant (MCP presence) উভয়ের গণনা ও
        // শ্রেণিবিভাগসহ। যে কোনো AI client এক কলেই পুরো active workforce দেখে।
        const result = await listWorkforce();
        return {
          content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );
}
