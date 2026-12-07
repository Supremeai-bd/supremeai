import { beforeEach, describe, expect, it, vi } from "vitest";
import { createEdgeGatewayApp } from "../app";
import { resetSessionVerifyCache } from "./edgeRuntime";

const env = {
  ADMIN_KEY: "test-admin-key",
  SUPABASE_URL: "https://primary.example.test",
  SUPABASE_SERVICE_ROLE_KEY: "primary-test-key",
  CONTROL_PLANE_SUPABASE_URL: "https://control.example.test",
  CONTROL_PLANE_SUPABASE_KEY: "control-test-key",
};
const policy = {
  scopeType: "client",
  scopeValue: "test-client",
  toolName: "github_list_prs",
  effect: "allow",
  priority: 0,
};

function setup() {
  const calls: { url: string; init?: RequestInit }[] = [];
  const fetchMock = vi.fn(
    async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push({ url, init });
      if (url.includes("audit_logs"))
        return new Response(null, { status: 201 });
      return Response.json([
        { id: "row-1", ...JSON.parse(String(init?.body || "{}")) },
      ]);
    },
  );
  const app = createEdgeGatewayApp({ fetch: fetchMock as typeof fetch });
  const request = (
    suffix: string,
    method = "GET",
    body?: unknown,
    auth = true,
    bindings = env,
  ) =>
    app.request(
      `https://edge.example.test/api/admin/tool-access/${suffix}`,
      {
        method,
        headers: {
          ...(auth ? { "X-Admin-Token": "test-admin-key" } : {}),
          "Content-Type": "application/json",
        },
        ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
      },
      bindings,
    );
  return { calls, fetchMock, request };
}

describe("অ্যাডমিন tool-access: canonical private Edge API", () => {
  beforeEach(() => resetSessionVerifyCache());

  it.each(["overview", "policies", "capabilities"])(
    "anonymous %s read প্রত্যাখ্যান করে",
    async (suffix) => {
      const { request, calls } = setup();
      expect((await request(suffix, "GET", undefined, false)).status).toBe(401);
      expect(calls).toHaveLength(0);
    },
  );

  it.each(["policies", "capabilities"])(
    "anonymous %s mutation SSOT ছোঁয় না",
    async (suffix) => {
      const { request, calls } = setup();
      expect((await request(suffix, "POST", policy, false)).status).toBe(401);
      expect(calls.filter((c) => !c.url.includes("audit_logs"))).toHaveLength(
        0,
      );
    },
  );

  it("authenticated non-admin session 403 পায়", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL) =>
      Response.json({
        email: "user@example.test",
        role: "user",
        user_id: "user-1",
      }),
    );
    const app = createEdgeGatewayApp({ fetch: fetchMock as typeof fetch });
    const res = await app.request(
      "https://edge.example.test/api/admin/tool-access/overview",
      {
        headers: { Authorization: "Bearer test-user-session" },
      },
      env,
    );
    expect(res.status).toBe(403);
    expect(
      fetchMock.mock.calls.every(
        (args) => !String(args[0]).includes("tool_access_policy"),
      ),
    ).toBe(true);
  });

  it("overview Tower-এর control-plane DB পড়ে, browser-এ key পাঠায় না", async () => {
    const { request, calls } = setup();
    const res = await request("overview");
    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({
      counts: { policies: 1, capabilities: 1, tools: 1 },
    });
    expect(calls).toHaveLength(3);
    for (const call of calls) {
      expect(call.url).toMatch(/^https:\/\/control\.example\.test\/rest\/v1\//);
      expect(new Headers(call.init?.headers).get("apikey")).toBe(
        "control-test-key",
      );
    }
  });

  it("control URL থাকলে primary key ধার করে না", async () => {
    const { request, calls } = setup();
    const res = await request("overview", "GET", undefined, true, {
      ...env,
      CONTROL_PLANE_SUPABASE_KEY: "",
    });
    expect(res.status).toBe(503);
    expect(calls).toHaveLength(0);
  });

  it("control env না থাকলে Tower-এর মতো primary DB ব্যবহার করে", async () => {
    const { request, calls } = setup();
    const res = await request("policies", "GET", undefined, true, {
      ...env,
      CONTROL_PLANE_SUPABASE_URL: "",
      CONTROL_PLANE_SUPABASE_KEY: "",
    });
    expect(res.status).toBe(200);
    expect(calls[0].url).toMatch(/^https:\/\/primary\.example\.test/);
    expect(new Headers(calls[0].init?.headers).get("apikey")).toBe(
      "primary-test-key",
    );
  });

  it("policy upsert merge-duplicates, priority zero এবং server actor সংরক্ষণ করে", async () => {
    const { request, calls } = setup();
    const res = await request("policies", "POST", {
      ...policy,
      updated_by: "spoofed-actor",
    });
    expect(res.status).toBe(200);
    const write = calls.find((c) => c.url.includes("on_conflict="))!;
    expect(new Headers(write.init?.headers).get("Prefer")).toContain(
      "resolution=merge-duplicates",
    );
    expect(JSON.parse(String(write.init?.body))).toMatchObject({
      priority: 0,
      effect: "allow",
      scope_type: "client",
    });
    expect(JSON.parse(String(write.init?.body)).updated_by).not.toBe(
      "spoofed-actor",
    );
    expect(
      calls.some(
        (c) => c.url === "https://control.example.test/rest/v1/audit_logs",
      ),
    ).toBe(true);
  });

  it("capability-র scope, approval ও priority সংরক্ষণ করে", async () => {
    const { request, calls } = setup();
    expect(
      (
        await request("capabilities", "POST", {
          patternType: "prefix",
          pattern: "github_",
          access: "restricted",
          riskLevel: "R4",
          dataClass: "secret",
          requiredScope: "repo:read",
          approvalRequired: true,
          priority: 0,
          description: "পরীক্ষা",
        })
      ).status,
    ).toBe(200);
    const body = JSON.parse(
      String(calls.find((c) => c.url.includes("on_conflict="))!.init?.body),
    );
    expect(body).toMatchObject({
      required_scope: "repo:read",
      approval_required: true,
      priority: 0,
      description: "পরীক্ষা",
    });
  });

  it.each([
    { ...policy, priority: -1 },
    { ...policy, priority: 1.1 },
    { ...policy, effect: "admin" },
    { ...policy, toolName: "bad tool" },
    { ...policy, scopeValue: " " },
  ])("invalid policy write ব্লক করে", async (body) => {
    const { request, calls } = setup();
    expect((await request("policies", "POST", body)).status).toBe(400);
    expect(
      calls.filter((c) => c.url.includes("tool_access_policy")),
    ).toHaveLength(0);
  });

  it("body byte budget অতিক্রম করলে write করে না", async () => {
    const { request, calls } = setup();
    expect(
      (
        await request("policies", "POST", {
          ...policy,
          extra: "x".repeat(17_000),
        })
      ).status,
    ).toBe(413);
    expect(
      calls.filter((c) => c.url.includes("tool_access_policy")),
    ).toHaveLength(0);
  });

  it("delete route unknown id-তে 404 দেয় এবং method guard আছে", async () => {
    const { request, fetchMock } = setup();
    fetchMock.mockImplementation(async () => Response.json([]));
    expect((await request("policies/row-absent", "DELETE")).status).toBe(404);
    expect((await request("policies", "PATCH", policy)).status).toBe(405);
  });

  it("PostgREST failure/invalid shape-এ false success বা raw secret ফেরায় না", async () => {
    const { request, fetchMock } = setup();
    fetchMock.mockImplementation(
      async () =>
        new Response("private DB failure control-test-key", { status: 500 }),
    );
    const res = await request("overview");
    expect(res.status).toBe(502);
    expect(await res.text()).not.toContain("control-test-key");
    fetchMock.mockImplementation(async () =>
      Response.json({ unexpected: true }),
    );
    expect((await request("overview")).status).toBe(502);
  });

  it("row pagination সব page যোগ করে", async () => {
    const { request, fetchMock } = setup();
    fetchMock.mockImplementation(async (input) =>
      Response.json(
        String(input).includes("offset=0")
          ? Array.from({ length: 500 }, (_, id) => ({ id }))
          : [{ id: 500 }],
      ),
    );
    const res = await request("policies");
    expect(res.status).toBe(200);
    expect((await res.json()).policies).toHaveLength(501);
  });
});
