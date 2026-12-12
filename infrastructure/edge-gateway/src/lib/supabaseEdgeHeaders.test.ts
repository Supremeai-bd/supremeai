/**
 * বাংলা মন্তব্য (#2230 A5): Supabase হেডার একক helper-এর চুক্তি — লিগ্যাসি JWT কী-তে
 * `apikey` + `Authorization: Bearer`, নতুন opaque কী (`sb_secret_*` / `sb_publishable_*`)-তে
 * শুধু `apikey` (PostgREST JWS ডিকোড এররে 401 এড়াতে)। সঙ্গে একটি রিগ্রেশন গার্ড: `src/`-এ
 * আবার কোনো ইনলাইন `apikey` + একই কী-র `Bearer` যুক্তি ফিরে এলে টেস্ট লাল হবে।
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { buildSupabaseEdgeHeaders, isSupabaseOpaqueApiKey } from './edgeRuntime';

const SRC_DIR = fileURLToPath(new URL('../', import.meta.url));

function listSourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...listSourceFiles(full));
    else if (entry.endsWith('.ts') && !entry.endsWith('.test.ts')) out.push(full);
  }
  return out;
}

describe('buildSupabaseEdgeHeaders (#2230 A5)', () => {
  it('লিগ্যাসি JWT কী-তে apikey + Authorization: Bearer', () => {
    expect(buildSupabaseEdgeHeaders('legacy-jwt-token')).toEqual({
      apikey: 'legacy-jwt-token',
      'Content-Type': 'application/json',
      Authorization: 'Bearer legacy-jwt-token',
    });
  });

  it.each(['sb_secret_test', 'sb_publishable_test', '  sb_secret_padded  '])(
    'opaque কী %s-তে Authorization যায় না',
    (key) => {
      const headers = buildSupabaseEdgeHeaders(key, { Accept: 'application/json' });
      expect(headers.apikey).toBe(key.trim());
      expect(headers.Authorization).toBeUndefined();
      expect(headers.Accept).toBe('application/json');
      expect(headers['Content-Type']).toBe('application/json');
    }
  );

  it('explicitBearer লিগ্যাসি হলে সেটিই Bearer হয় (opaque কী-র সাথেও)', () => {
    expect(buildSupabaseEdgeHeaders('sb_secret_x', undefined, 'user-jwt').Authorization).toBe(
      'Bearer user-jwt'
    );
  });

  it('explicitBearer opaque বা খালি হলে Authorization যায় না', () => {
    expect(
      buildSupabaseEdgeHeaders('legacy-jwt', undefined, 'sb_publishable_y').Authorization
    ).toBeUndefined();
    expect(buildSupabaseEdgeHeaders('legacy-jwt', undefined, '   ').Authorization).toBeUndefined();
  });

  it('extra হেডার শেষে মার্জ হয়', () => {
    expect(buildSupabaseEdgeHeaders('legacy-jwt', { Prefer: 'return=minimal' })).toEqual({
      apikey: 'legacy-jwt',
      'Content-Type': 'application/json',
      Authorization: 'Bearer legacy-jwt',
      Prefer: 'return=minimal',
    });
  });

  it('isSupabaseOpaqueApiKey শুধু sb_ prefix-এ true', () => {
    expect(isSupabaseOpaqueApiKey('sb_secret_a')).toBe(true);
    expect(isSupabaseOpaqueApiKey(' sb_publishable_a ')).toBe(true);
    expect(isSupabaseOpaqueApiKey('eyJhbGciOiJIUzI1NiJ9.payload.sig')).toBe(false);
    expect(isSupabaseOpaqueApiKey('sb_secretx')).toBe(false);
  });
});

describe('inline Supabase key bearer guard (#2230 A5)', () => {
  it('src/-এ apikey + একই কী-র Authorization: Bearer আর নেই', () => {
    const offenders: string[] = [];
    const patterns = [
      /apikey:\s*([\w.$[\]']+)\s*,[\s\S]{0,160}?Authorization:\s*`Bearer \$\{\s*\1\s*\}`/g,
      /set\(\s*['"]apikey['"]\s*,\s*([^)]+)\)[\s\S]{0,160}?set\(\s*['"]Authorization['"]\s*,\s*`Bearer \$\{\s*\1\s*\}`/g,
    ];
    for (const file of listSourceFiles(SRC_DIR)) {
      const text = readFileSync(file, 'utf8');
      for (const pattern of patterns) {
        for (const match of text.matchAll(pattern)) {
          offenders.push(`${file.replace(SRC_DIR, 'src/')}: ${match[0].slice(0, 90)}`);
        }
      }
    }
    expect(offenders).toEqual([]);
  });
});
