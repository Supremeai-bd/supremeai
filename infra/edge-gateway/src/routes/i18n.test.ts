import { beforeEach, describe, expect, it, vi } from "vitest";
import { createI18nRoutes, validTranslation } from "./i18n";
import { createEdgeGatewayApp } from "../app";
import { resetSessionVerifyCache } from "../lib/edgeRuntime";

const env = {
  SUPABASE_URL: "https://db.example.test",
  SUPABASE_SERVICE_ROLE_KEY: "test-only-service",
  SUPREMEAI_BACKEND_URL: "https://core.example.test",
};
const source = { greeting: "Hello {{name}}", count: "{count} chats" };
const translated = {
  greeting: "Bonjour {{name}}",
  count: "{count} discussions",
};
const partial = {
  source,
  sourceVersion: "v1",
  translations: { greeting: translated.greeting },
  complete: false,
  missingKeys: ["count"],
};
const complete = {
  ...partial,
  translations: translated,
  complete: true,
  missingKeys: [],
};

function setup(
  options: {
    saved?: boolean;
    readFailure?: boolean;
    busy?: boolean;
    output?: unknown;
    guest?: boolean;
    readbackFailure?: boolean;
    claimFailure?: boolean;
  } = {},
) {
  let reads = 0;
  const fetcher = vi.fn(
    async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/me"))
        return Response.json({
          email: "user@example.test",
          is_guest: options.guest,
        });
      if (url.endsWith("/rpc/ui_translation_snapshot")) {
        reads++;
        if (options.readFailure || (reads > 1 && options.readbackFailure))
          return new Response("", { status: 503 });
        return Response.json(reads === 1 ? partial : complete);
      }
      if (url.endsWith("/rpc/claim_ui_translation_batch")) {
        if (options.claimFailure) return new Response("", { status: 503 });
        return Response.json(
          options.busy
            ? null
            : { token: "lease-test", source: { count: source.count } },
        );
      }
      if (url.endsWith("/v1/chat/completions")) {
        expect(init?.headers).toMatchObject({
          Authorization: "Bearer test-only-user",
        });
        const payload = JSON.parse(String(init?.body));
        expect(payload.model).toBe("auto");
        expect(JSON.parse(payload.messages[1].content)).toEqual({
          count: source.count,
        });
        return Response.json({
          choices: [
            {
              message: {
                content: JSON.stringify(
                  options.output ?? { count: translated.count },
                ),
              },
            },
          ],
        });
      }
      if (url.endsWith("/rpc/finish_ui_translation_batch"))
        return Response.json(options.saved !== false);
      throw new Error(`Unexpected fetch: ${url}`);
    },
  );
  const app = createI18nRoutes({ fetch: fetcher });
  const request = (auth = true, lang = "fr") =>
    app.request(
      `https://edge.example.test/api/i18n/${lang}`,
      auth ? { headers: { Authorization: "Bearer test-only-user" } } : {},
      env,
    );
  return { fetcher, request };
}

describe("DB-first translation backfill", () => {
  beforeEach(resetSessionVerifyCache);
  it("reads the database and translates only missing keys through the existing authenticated pool", async () => {
    const { request, fetcher } = setup();
    const response = await request();
    expect(response.headers.get("Cache-Control")).toBe("no-store");
    expect(await response.json()).toMatchObject({
      translations: translated,
      source: "auto-translated",
      complete: true,
      persisted: true,
      sourceVersion: "v1",
    });
    const finish = fetcher.mock.calls.find(([url]) =>
      String(url).endsWith("/finish_ui_translation_batch"),
    );
    expect(JSON.parse(String(finish?.[1]?.body))).toEqual({
      p_lang: "fr",
      p_token: "lease-test",
      p_values: { count: translated.count },
    });
  });
  it("never triggers paid generation on an anonymous read", async () => {
    const { request, fetcher } = setup();
    expect(await (await request(false)).json()).toMatchObject({
      source: "database",
      complete: false,
      translations: partial.translations,
      error: "sign-in-required",
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it("never triggers paid generation for a guest session", async () => {
    const { request, fetcher } = setup({ guest: true });
    await request();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it("returns unsaved truth when the atomic save is rejected", async () => {
    const { request } = setup({ saved: false });
    expect(await (await request()).json()).toMatchObject({
      complete: false,
      persisted: false,
      source: "auto-translated",
      error: "save-failed",
      translations: translated,
    });
  });
  it("never claims complete when save succeeds but readback fails", async () => {
    const { request } = setup({ readbackFailure: true });
    expect(await (await request()).json()).toMatchObject({
      complete: false,
      persisted: true,
      error: "readback-failed",
    });
  });
  it("does not generate if another worker owns the DB lease", async () => {
    const { request, fetcher } = setup({ busy: true });
    expect(await (await request()).json()).toMatchObject({
      complete: false,
      source: "database",
    });
    expect(fetcher).toHaveBeenCalledTimes(3);
  });
  it("fails closed on database outage instead of treating it as an empty dictionary", async () => {
    const { request, fetcher } = setup({ readFailure: true });
    expect((await request()).status).toBe(503);
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it("does not generate on claim failure", async () => {
    const { request, fetcher } = setup({ claimFailure: true });
    expect(await (await request()).json()).toMatchObject({
      error: "backfill-unavailable",
    });
    expect(fetcher).toHaveBeenCalledTimes(3);
  });
  it.each([
    { count: "missing placeholder" },
    { count: ["not string"] },
    { count: translated.count, extra: "oops" },
  ])(
    "rejects invalid model output and releases the lease without saving it: %j",
    async (output) => {
      const { request, fetcher } = setup({ output });
      expect(await (await request()).json()).toMatchObject({
        complete: false,
        source: "database",
        error: "translation-invalid",
      });
      const finish = fetcher.mock.calls.find(([url]) =>
        String(url).endsWith("/finish_ui_translation_batch"),
      );
      expect(JSON.parse(String(finish?.[1]?.body)).p_values).toBeNull();
    },
  );
  it.each(["bad_code", "english", "fr--ca"])(
    "rejects malformed locales before any IO: %s",
    async (lang) => {
      const { request, fetcher } = setup();
      expect((await request(true, lang)).status).toBe(400);
      expect(fetcher).not.toHaveBeenCalled();
    },
  );
  it("does not require provider or auth when the database dictionary is complete", async () => {
    const fetcher = vi.fn(async () => Response.json(complete));
    const app = createI18nRoutes({ fetch: fetcher });
    const res = await app.request("/api/i18n/fr", {}, env);
    expect(await res.json()).toMatchObject({
      source: "database",
      complete: true,
      persisted: true,
    });
    expect(fetcher).toHaveBeenCalledOnce();
  });
});

describe("placeholder validation", () => {
  it("keeps duplicate placeholders and printf positions", () => {
    expect(
      validTranslation(
        { a: "{{x}} {y} %1$d %s {y}" },
        { a: "%s {y} {{x}} %1$d {y}" },
      ),
    ).toBe(true);
    expect(validTranslation({ a: "{y} {y}" }, { a: "{y}" })).toBe(false);
  });
});

// বাংলা মন্তব্য: app-এর generic relay-র আগেই dictionary route নিবন্ধিত থাকতে হবে।
it("registers dictionary reads in the actual private gateway app", async () => {
  const fetcher = vi.fn(async (_input: RequestInfo | URL) =>
    Response.json(complete),
  );
  const app = createEdgeGatewayApp({ fetch: fetcher });
  const response = await app.request("/api/i18n/fr", {}, env);
  expect(await response.json()).toMatchObject({
    lang: "fr",
    source: "database",
    complete: true,
  });
  expect(String(fetcher.mock.calls[0]?.[0])).toContain(
    "/rpc/ui_translation_snapshot",
  );
});

it("does not perform paid generation on a cookie-only GET", async () => {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    if (String(input).endsWith("/api/v1/auth/me"))
      return Response.json({ email: "cookie@example.test" });
    return Response.json(partial);
  });
  const app = createI18nRoutes({ fetch: fetcher });
  const response = await app.request(
    "/api/i18n/fr",
    { headers: { Cookie: "session=test-only" } },
    env,
  );
  expect(await response.json()).toMatchObject({
    complete: false,
    error: "sign-in-required",
  });
  expect(fetcher).toHaveBeenCalledTimes(2);
});

// বাংলা মন্তব্য (#3239): /languages DB অনুপলব্ধ হলেও 503 নয় — bundled তালিকা।
describe("languages list bundled fallback (#3239)", () => {
  it("returns the bundled list when Supabase admin config is absent", async () => {
    const app = createI18nRoutes({ fetch: vi.fn() });
    const response = await app.request("/api/i18n/languages", {}, {});
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body.source).toBe("bundled");
    expect(body.languages).toContain("en");
    expect(body.languages).toContain("bn");
    expect(response.headers.get("Cache-Control")).toContain("max-age=60");
  });

  it("returns the bundled list when the dictionary query fails", async () => {
    const fetcher = vi.fn(async () => new Response("", { status: 503 }));
    const app = createI18nRoutes({ fetch: fetcher });
    const response = await app.request("/api/i18n/languages", {}, env);
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body.source).toBe("bundled");
    expect(body.languages).toContain("en");
  });

  it("keeps the database source when the query succeeds", async () => {
    const fetcher = vi.fn(async () =>
      Response.json([{ lang_code: "en" }, { lang_code: "bn" }]),
    );
    const app = createI18nRoutes({ fetch: fetcher });
    const response = await app.request("/api/i18n/languages", {}, env);
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({
      source: "database",
      languages: ["en", "bn"],
    });
  });
});
