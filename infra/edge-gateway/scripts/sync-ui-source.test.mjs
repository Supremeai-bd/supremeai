import { describe, expect, it, vi } from 'vitest';
import { parseEnglishSource, syncUiSource } from './sync-ui-source.mjs';

const sha = 'a'.repeat(40);
const source = `export const EN_DICT = { hello: 'Hello {{name}}', 'send': "Send" }; export type Keys = keyof typeof EN_DICT;`;
const dictionary = { hello: 'Hello {{name}}', send: 'Send' };
const env = { SUPABASE_URL: 'https://database.example.test', SUPABASE_SERVICE_ROLE_KEY: 'test-only-service', GH_TOKEN: 'test-only-github' };
function setup(options = {}) {
  let mainReads = 0;
  let snapshots = 0;
  const fetcher = vi.fn(async (input, init) => {
    const url = String(input);
    if (url.endsWith('/commits/main')) return Response.json({ sha: options.stale && ++mainReads > 1 ? 'b'.repeat(40) : sha });
    if (url.includes('/contents/')) return new Response(options.source ?? source);
    expect(init.headers.Authorization).toBe('Bearer test-only-service');
    if (url.endsWith('/rpc/ui_translation_snapshot')) {
      snapshots++;
      if (options.migrationMissing && snapshots === 1) return new Response('', { status: 404 });
      if (snapshots === 1 && !options.current) return Response.json({ complete: false, source: null, translations: {}, missingKeys: [] });
      return Response.json({ complete: true, sourceVersion: 'hash', source: dictionary,
        translations: options.mismatch ? { hello: 'stale' } : dictionary, missingKeys: [] });
    }
    if (url.includes('/ui_translations?')) {
      expect(JSON.parse(init.body)).toMatchObject({ lang_code: 'en', translations: dictionary });
      return new Response(null, { status: options.writeFailure ? 403 : 201 });
    }
    throw new Error('unexpected request');
  });
  return fetcher;
}

describe('canonical private dictionary source deployment', () => {
  it('extracts only string data, preserving escapes, comments and placeholders', () => {
    expect(parseEnglishSource(`// comment\nexport const EN_DICT = { a: 'It\\\'s {count}', b: \`Line\\nTwo\` };`))
      .toEqual({ a: "It's {count}", b: 'Line\nTwo' });
  });
  it.each([
    `export const EN_DICT = { ...other };`,
    `export const EN_DICT = { get x() { throw Error('must not execute'); } };`,
    `export const EN_DICT = { a: execute() };`,
    `export const EN_DICT = { [execute()]: 'bad' };`,
    `export const EN_DICT = { a: 42 };`,
    `export const EN_DICT = { a: 'one', a: 'two' };`,
    `export let EN_DICT = { a: 'mutable' };`,
    `export const EN_DICT = {};`,
  ])('rejects dynamic/ambiguous source without executing it: %s', (text) => {
    expect(() => parseEnglishSource(text)).toThrow();
  });
  it('dry-runs without any database call or configuration', async () => {
    const fetcher = setup();
    expect(await syncUiSource({}, fetcher)).toEqual({ sha, count: 2, written: false });
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(String(fetcher.mock.calls[1][0])).toContain(`ref=${sha}`);
  });
  it('writes only English and confirms exact canonical snapshot readback', async () => {
    const fetcher = setup();
    expect(await syncUiSource(env, fetcher, { write: true })).toEqual({ sha, count: 2, written: true, sourceVersion: 'hash' });
    expect(fetcher).toHaveBeenCalledTimes(6);
  });
  it('does not rewrite an already-current canonical source', async () => {
    const fetcher = setup({ current: true });
    expect(await syncUiSource(env, fetcher, { write: true })).toEqual({ sha, count: 2, written: false, sourceVersion: 'hash' });
    expect(fetcher).toHaveBeenCalledTimes(4);
    expect(fetcher.mock.calls.some(([url]) => String(url).includes('/ui_translations?'))).toBe(false);
  });
  it.each([
    [{ stale: true }, /main changed/], [{ migrationMissing: true }, /database request failed/],
    [{ writeFailure: true }, /database request failed/], [{ mismatch: true }, /readback mismatch/],
  ])('fails closed without reporting a completed sync: %j', async (options, message) => {
    const fetcher = setup(options);
    await expect(syncUiSource(env, fetcher, { write: true })).rejects.toThrow(message);
    if (options.stale || options.migrationMissing) {
      expect(fetcher.mock.calls.some(([url]) => String(url).includes('/ui_translations?'))).toBe(false);
    }
  });
  it('rejects missing or non-HTTPS private configuration before a database call', async () => {
    for (const config of [{}, { ...env, SUPABASE_URL: 'http://database.example.test' }]) {
      const fetcher = setup();
      await expect(syncUiSource(config, fetcher, { write: true })).rejects.toThrow(/configuration/);
      expect(fetcher).toHaveBeenCalledTimes(2);
    }
  });
});
