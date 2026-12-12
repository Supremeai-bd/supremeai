/**
 * `GET /auth` — the public connection contract (owner directive 2026-12-11).
 *
 * বাংলা: name-only authentication তখনই কাজে লাগে যখন কোনো AI/operator এক
 * নজরে দেখতে পায় "কীভাবে যুক্ত হব, কোন role-এ টোকেন লাগে না, নাম না থাকলে
 * কী করব"। এই route সেই একমাত্র পাবলিক দরজা — কোনো secret, registry write বা
 * privileged state পড়ে না (শুধু নাম/role/status-এর তালিকা, token_hash কখনো নয়)।
 */
import { isSimpleNameAuthEnabled } from "../lib/simple_name_auth.js";
import { withTimestamp } from "../lib/timestamps.js";
import { listClients } from "../policy/client-registry.js";
import { writeJson, writeAuthGuide, type RouteContext } from "./common.js";

/** কতগুলো নাম দেখাব — free-tier রেসপন্স ছোট রাখতে bounded (বাকিটা /clients-এ)। */
const MAX_PUBLIC_CLIENTS = 50;

export async function handleAuthGuideRoutes(ctx: RouteContext): Promise<boolean> {
  const { req, res, url, pathname } = ctx;
  if ((pathname !== "/auth" && pathname !== "/auth/") || (req.method !== "GET" && req.method !== "HEAD")) return false;

  const asJson = /json/i.test(String(req.headers["accept"] ?? "")) || url.includes("format=json");
  if (!asJson) {
    res.writeHead(200, { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff" });
    res.end(req.method === "HEAD" ? undefined : writeAuthGuide(false));
    return true;
  }

  // Live view of which names exist and which are usable RIGHT NOW — the exact
  // question an operator asks before pasting a URL into a client.
  let clients: Array<{ name: string; role: string; status: string }> | undefined;
  let clientsError: string | undefined;
  try {
    clients = listClients("*", true)
      .filter((client) => client.status !== "revoked" && !client.id.startsWith("guest_") && !client.id.startsWith("named_"))
      .slice(0, MAX_PUBLIC_CLIENTS)
      .map((client) => ({ name: client.name, role: client.role, status: client.status }));
  } catch (err) {
    // Registry outage must not break the guide — say so instead of lying.
    clientsError = err instanceof Error ? err.message : String(err);
  }

  writeJson(res, 200, withTimestamp({
    ...JSON.parse(writeAuthGuide(true)),
    simple_auth_enabled: isSimpleNameAuthEnabled(),
    clients,
    clients_error: clientsError,
  }));
  return true;
}
