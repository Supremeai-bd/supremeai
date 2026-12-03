import assert from "node:assert/strict";

// বাংলা মন্তব্য: CLI-তে দেওয়া helper-ই import ও আচরণ-পরীক্ষা করি; no-op script নয়।
const helpers = process.argv.slice(2);
assert.deepEqual(helpers, ["test_fetch_stub.ts", "test_integration_harness.ts"]);
const stub = await import(`./${helpers[0]}`) as typeof import("./test_fetch_stub.js");
const harness = await import(`./${helpers[1]}`) as typeof import("./test_integration_harness.js");
const originalFetch = globalThis.fetch;
const originalContext = harness.RequestContextStore.get();
try {
  const { recorded, setResponder } = stub.installFetchStub({ ok: true });
  assert.deepEqual(await (await fetch("https://helper.test.invalid/default")).json(), { ok: true });
  assert.deepEqual(recorded[0], { url: "https://helper.test.invalid/default", method: "GET", body: undefined });
  setResponder((request) => ({ status: 201, body: { method: request.method, body: request.body } }));
  const posted = await fetch("https://helper.test.invalid/create", { method: "POST", body: "fixture" });
  assert.equal(posted.status, 201);
  assert.deepEqual(await posted.json(), { method: "POST", body: "fixture" });
  setResponder(() => ({ status: 403, body: "denied" }));
  assert.equal(await (await fetch("https://helper.test.invalid/denied")).text(), "denied");

  // বাংলা মন্তব্য: nested ও parallel role context পরস্পরে leak করতে পারবে না।
  await stub.runAs("agent", async () => {
    assert.equal(harness.RequestContextStore.get()?.role, "agent");
    await stub.runAs("viewer", async () => assert.equal(harness.RequestContextStore.get()?.role, "viewer"));
    assert.equal(harness.RequestContextStore.get()?.role, "agent");
  });
  await Promise.all(["viewer", "admin"].map((role) => stub.runAs(role as "viewer" | "admin", async () => {
    await Promise.resolve();
    assert.equal(harness.RequestContextStore.get()?.role, role);
  })));
  assert.equal(harness.RequestContextStore.get(), originalContext);

  const handlers = await harness.captureTools(async (server) => {
    const tools = server as { tool: (name: string, ...args: unknown[]) => void };
    tools.tool("fixture.echo", "description", {}, async (args: Record<string, unknown>) => ({ content: [{ type: "text", text: String(args.value) }] }));
  });
  assert.equal(handlers.size, 1);
  assert.deepEqual(await handlers.get("fixture.echo")!({ value: "hello" }), { content: [{ type: "text", text: "hello" }] });
  const registrationError = new Error("registration fixture");
  await assert.rejects(() => harness.captureTools(async () => { throw registrationError; }), (error) => error === registrationError);

  const beforeMock = globalThis.fetch;
  const replacement: typeof fetch = async () => harness.jsonResponse({ ok: true });
  await harness.withMockFetch(replacement, async () => {
    assert.equal(globalThis.fetch, replacement);
    assert.deepEqual(await (await fetch("https://helper.test.invalid/mock")).json(), { ok: true });
  });
  assert.equal(globalThis.fetch, beforeMock);
  const callbackError = new Error("callback fixture");
  await assert.rejects(() => harness.withMockFetch(replacement, async () => { throw callbackError; }), (error) => error === callbackError);
  assert.equal(globalThis.fetch, beforeMock, "fetch must be restored even after rejection");
  const response = harness.jsonResponse({ denied: true }, 403);
  assert.equal(response.status, 403);
  assert.equal(response.headers.get("content-type"), "application/json");
  assert.deepEqual(await response.json(), { denied: true });
  assert.equal(harness.agentCtx.role, "agent");
  assert.equal(harness.viewerCtx.role, "viewer");
  assert.equal(harness.agentCtx.authenticated, true);
  assert.equal(harness.viewerCtx.tenantBound, false);
  console.log("Helper contracts PASS: fetch recording/responder, role isolation, tool capture, response construction, success/error cleanup");
} finally {
  globalThis.fetch = originalFetch;
}
