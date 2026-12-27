/**
 * Primed `role_scopes` DB map — leaf state module (কোনো import নেই)।
 *
 * বাংলা (2026-12-27): Supabase store hydration-এর সময় এই map prime হয়;
 * `client-scopes.ts` এটা পড়ে effective scopes ঠিক করে। আলাদা leaf ফাইল রাখার
 * কারণ: store → client-scopes → client-registry সরাসরি import চক্র তৈরি করে
 * (TDZ ReferenceError, supabase-store টেস্টে ধরা পড়েছিল) — state leaf-এ থাকলে
 * চক্র ভাঙে।
 */
export type RoleScopesMap = Partial<Record<string, string[]>>;

let primedRoleScopes: RoleScopesMap = {};

export function primeRoleScopes(map: RoleScopesMap | null | undefined): void {
  primedRoleScopes = map ?? {};
}

export function getPrimedRoleScopes(): Readonly<RoleScopesMap> {
  return primedRoleScopes;
}
