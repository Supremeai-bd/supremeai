/**
 * Central task-queue routes (/tasks*, #2596).
 *
 * Moved out of src/http_server.ts (line-budget hotspot); behaviour unchanged (byte-identical responses).
 * The auth / step-up / CORS gate still runs in http_server.ts BEFORE any of these
 * handlers; each handler returns true when it wrote the response, false to fall through.
 */
import { withTimestamp } from "../lib/timestamps.js";
import { claimTask, completeTask, ensureFreshSync, heartbeatTask, listTasks, refreshFromGitHub, taskQueueStatus, isGithubLocked } from "../tasks/task-registry.js";
import { type RouteContext, writeJson, MAX_REQUEST_BYTES } from "./common.js";

/**
 * বাংলা মন্তব্য: /tasks/{claim,heartbeat,complete}-এর অভিন্ন খোলস — admin/agent gate (401/403),
 * MAX_REQUEST_BYTES-সীমার UTF-8 বডি (413), JSON parse; handler-এর যেকোনো throw → 400।
 */
function taskJsonRoute(ctx: RouteContext, handle: (input: any) => void): true {
  const { req, res, role } = ctx;
  if (role !== "admin" && role !== "agent") {
    writeJson(res, role ? 403 : 401, { error: role ? "Forbidden: agent or admin role required" : "Unauthorized: Invalid or missing MCP Bearer token" }, { "WWW-Authenticate": "Bearer" });
    return true;
  }
  let body = "";
  // বাংলা মন্তব্য: Buffer-chunk সরাসরি toString() করলে chunk-সীমায় ভাঙা বহু-বাইট UTF-8 অক্ষর (বাংলা) U+FFFD হয়ে যায় — setEncoding Node-এর StringDecoder দিয়ে অক্ষর জোড়া লাগায়
  req.setEncoding("utf8");
  req.on("data", (chunk: string) => {
    body += chunk.toString();
    if (body.length > MAX_REQUEST_BYTES) {
      req.destroy();
      writeJson(res, 413, { error: "Payload too large" });
      return;
    }
  });
  req.on("end", () => {
    try {
      handle(JSON.parse(body || "{}"));
    } catch (error) {
      writeJson(res, 400, { error: (error as Error).message });
    }
  });
  return true;
}

export async function handleTaskRoutes(ctx: RouteContext): Promise<boolean> {
  const { req, res, pathname, role } = ctx;
  // ── #2596: সেন্ট্রাল টাস্ক কিউ এন্ডপয়েন্ট ─────────────────────────────
  // বাংলা মন্তব্য: এজেন্টরা এখন টাস্ক খোঁজা/ক্লেইম/হার্টবিট/সমাপ্তির জন্য টাওয়ারেই
  // আসবে — GitHub API-তে সরাসরি হাত দিয়ে rate-limit শেষ করার দরকার নেই।
  // অ্যাক্সেস: admin + agent (viewer/public নয় — লিজ নেওয়া write-অপারেশন)।
  if (pathname === "/tasks" && req.method === "GET") {
    if (role !== "admin" && role !== "agent") {
      writeJson(res, role ? 403 : 401, { error: role ? "Forbidden: agent or admin role required" : "Unauthorized: Invalid or missing MCP Bearer token" }, { "WWW-Authenticate": "Bearer" });
      return true;
    }
    // বাসি ক্যাশ হলে ব্যাকগ্রাউন্ড সিঙ্ক (non-blocking) — ?refresh=1 হলে force-await।
    const forceRefresh = new URL(req.url ?? "/", `http://${req.headers.host || "localhost"}`).searchParams.get("refresh") === "1";
    if (forceRefresh) {
      await refreshFromGitHub();
    } else {
      ensureFreshSync();
    }
    const tasks = listTasks();
    writeJson(res, 200, withTimestamp({
      tasks: tasks.map((t) => ({ ...t, claimToken: undefined, githubLocked: isGithubLocked(t) })),
      status: taskQueueStatus(),
    }));
    return true;
  }

  if (pathname === "/tasks/claim" && req.method === "POST") {
    return taskJsonRoute(ctx, (input) => {
      const result = claimTask({ issue: input.issue, slot: input.slot, agent: input.agent });
      if (!result.ok) {
        writeJson(res, result.reason === "not-found" ? 404 : 409, withTimestamp({ ok: false, reason: result.reason, error: result.error, heldBy: result.heldBy ?? undefined }));
        return;
      }
      writeJson(res, 200, withTimestamp({
        ok: true,
        issue: result.task.issue,
        state: result.task.state,
        claimToken: result.claimToken,
        leaseExpiresAtMs: result.leaseExpiresAtMs,
        idempotentReclaim: result.idempotentReclaim,
        // বাংলা: টোকেন একবারই ফেরানো হয় — কিউ লিস্টিং-এ কখনো ফাঁস হবে না।
        task: { ...result.task, claimToken: undefined },
      }));
    });
  }

  if (pathname === "/tasks/heartbeat" && req.method === "POST") {
    return taskJsonRoute(ctx, (input) => {
      const result = heartbeatTask({ issue: input.issue, slot: input.slot, claimToken: input.claimToken });
      if (!result.ok) {
        writeJson(res, result.reason === "not-found" ? 404 : 409, withTimestamp({ ok: false, reason: result.reason, error: result.error }));
        return;
      }
      writeJson(res, 200, withTimestamp({ ok: true, issue: result.task.issue, state: result.task.state, leaseExpiresAtMs: result.leaseExpiresAtMs, lastHeartbeatAt: result.task.lastHeartbeatAt }));
    });
  }

  if (pathname === "/tasks/complete" && req.method === "POST") {
    return taskJsonRoute(ctx, (input) => {
      const result = completeTask({
        issue: input.issue,
        slot: input.slot,
        claimToken: input.claimToken,
        knowledge: input.knowledge,
    });
    if (!result.ok) {
      const status = result.reason === "not-found" ? 404 : result.reason === "already-completed" ? 410 : 409;
      writeJson(res, status, withTimestamp({ ok: false, reason: result.reason, error: result.error }));
      return;
    }
    writeJson(res, 200, withTimestamp({ ok: true, issue: result.task.issue, state: result.task.state, completedAt: result.task.completedAt, knowledge: result.task.knowledge ?? null }));
    });
  }
  return false;
}
