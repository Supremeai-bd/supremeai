import { describe, expect, it, vi } from 'vitest';
import { createI18nRoutes } from './i18n';

// বাংলা মন্তব্য: catalog শুধু DB-র language code relay করে; secret বা translation generator নয়।
describe('database language discovery', () => {
  it('reads language codes from the existing public-read dictionary table', async () => {
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValue(
        Response.json([
          { lang_code: 'en' },
          { lang_code: 'it' },
          { lang_code: 'zh-hant-tw' },
          { lang_code: '../bad' },
          { lang_code: 'it' },
        ])
      );
    const app = createI18nRoutes({ fetch: fetcher });
    const result = await app.request(
      '/api/i18n/languages',
      {},
      {
        SUPABASE_URL: 'https://database.example.test/',
        SUPABASE_ANON_KEY: 'fixture-only',
      }
    );
    expect(result.status).toBe(200);
    expect(await result.json()).toEqual({
      languages: ['en', 'it', 'zh-hant-tw'],
      source: 'database',
    });
    expect(String(fetcher.mock.calls[0][0])).toContain('/rest/v1/ui_translations?select=lang_code');
  });
  it('falls back to the bundled supported-language list when the database is unavailable (#3239)', async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response('', { status: 503 }));
    const result = await createI18nRoutes({ fetch: fetcher }).request(
      '/api/i18n/languages',
      {},
      {
        SUPABASE_URL: 'https://database.example.test',
        SUPABASE_ANON_KEY: 'fixture-only',
      }
    );
    expect(result.status).toBe(200);
    const body = (await result.json()) as { languages: string[]; source: string };
    expect(body.source).toBe('bundled');
    expect(body.languages).toContain('en');
    expect(body.languages).toContain('bn');
    expect(body.languages.length).toBeGreaterThan(2);
  });
  it('falls back to the bundled list when database env is not configured (#3239)', async () => {
    const fetcher = vi.fn<typeof fetch>();
    const result = await createI18nRoutes({ fetch: fetcher }).request(
      '/api/i18n/languages',
      {},
      {}
    );
    expect(result.status).toBe(200);
    const body = (await result.json()) as { languages: string[]; source: string };
    expect(body.source).toBe('bundled');
    expect(fetcher).not.toHaveBeenCalled();
  });
});
