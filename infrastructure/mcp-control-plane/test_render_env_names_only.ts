// বাংলা মন্তব্য: render.get_env_vars / get_env_var_keys কখনো env value ফেরত দেবে না — শুধু নাম (owner policy 2026-12-04)।
// আগের maskSecretValue() heuristic-এ *_PASS, *_PWD, BASIC_AUTH, webhook URL, Telegram bot token, Google "AIza" key,
// session cookie ইত্যাদি আসল value হুবহু বেরিয়ে যেত। এই টেস্ট সেই regression আটকায়।
import assert from "node:assert/strict";
import { RequestContextStore, type RequestContext } from "./src/policy/auth.context.js";
import { registerRenderTools } from "./src/tools/render.tools.js";

type ToolHandler = (args: Record<string, unknown>) => Promise<{ isError?: boolean; content: Array<{ type: string; text: string }> }>;

async function captureTools(registerFn: (server: any) => Promise<void>): Promise<Map<string, ToolHandler>> {
  const handlers = new Map<string, ToolHandler>();
  await registerFn({ tool(name: string, ...rest: unknown[]) { handlers.set(name, rest[rest.length - 1] as ToolHandler); } });
  return handlers;
}

// Synthetic placeholders shaped like real credentials (none of these are live secrets).
const SECRET_VALUES: Record<string, string> = {
  SMTP_PASS: "hunter2hunter2x",
  ADMIN_PWD: "Sup3rS3cret!",
  BASIC_AUTH: "admin:Sup3rS3cretPw",
  SLACK_WEBHOOK_URL: "https://hooks.slack.com/services/T0000000/B0000000/XXXXXXXXXXXXXXXXXXXXXXXX",
  TELEGRAM_BOT: "123456789:AAHfakefakefakefakefakefakefakefak",
  GEMINI_API: "AIzaSyFAKEfakeFAKEfakeFAKEfakeFAKEfake1",
  SESSION_COOKIE: "s%3Aabc123def456ghi789.jkl012mno345",
  PUBLIC_SITE_URL: "https://example.invalid",
};

process.env.RENDER_API_KEY_1 = process.env.RENDER_API_KEY_1 || "rnd_test_placeholder";
const originalFetch = globalThis.fetch;
const requested: string[] = [];
globalThis.fetch = (async (input: RequestInfo | URL) => {
  requested.push(String(input));
  const body = [
    ...Object.entries(SECRET_VALUES).map(([key, value]) => ({ envVar: { key, value } })),
    { envVar: { key: "EMPTY_ONE", value: "" } },
  ];
  return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
}) as typeof fetch;

const adminCtx: RequestContext = { role: "admin", authenticated: true, tenantBound: false };

try {
  const handlers = await captureTools(registerRenderTools);
  await RequestContextStore.run(adminCtx, async () => {
    for (const [tool, args] of [
      ["render.get_env_vars", { accountId: "render-primary", serviceId: "srv-1" }],
      ["render.get_env_vars", { accountId: "render-primary", serviceId: "srv-1", keysOnly: true }],
      ["render.get_env_var_keys", { accountId: "render-primary", serviceId: "srv-1" }],
    ] as const) {
      const res = await handlers.get(tool)!(args as Record<string, unknown>);
      assert.notEqual(res.isError, true, `${tool} should succeed for admin: ${res.content[0]?.text}`);
      const text = res.content.map((c) => c.text).join("\n");
      for (const [key, value] of Object.entries(SECRET_VALUES)) {
        assert.ok(text.includes(key), `${tool}: name ${key} listed`);
        assert.ok(!text.includes(value), `${tool}: value of ${key} must never be returned`);
      }
    }
    const full = JSON.parse((await handlers.get("render.get_env_vars")!({ accountId: "render-primary", serviceId: "srv-1" })).content[0].text);
    assert.deepEqual(Object.keys(full[0]).sort(), ["hasValue", "key"], "objects carry only key + hasValue");
    assert.equal(full.find((e: any) => e.key === "SMTP_PASS").hasValue, true);
    assert.equal(full.find((e: any) => e.key === "EMPTY_ONE").hasValue, false);
  });
  assert.ok(requested.every((u) => u.includes("limit=100")), "pages at Render's max limit (100)");
} finally {
  globalThis.fetch = originalFetch;
}
console.log("✅ test_render_env_names_only: Render env tools return names only, never values");
