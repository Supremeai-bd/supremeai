import { readFileSync } from "node:fs";
import { httpRequest, type HttpOptions, type HttpResponse } from "./http.js";

// বাংলা: Docker-এর বিদ্যমান COPY sidecars-এ static SSOT-ও যায়; TS/Python আলাদা তালিকা নয়।
export const labelPolicy = JSON.parse(readFileSync(new URL("../../sidecars/issue_label_policy.json", import.meta.url), "utf8")) as {
  version: number; human: Record<string, string[]>; aliases: Record<string, string>;
  system_exact: string[]; system_patterns: string[]; canonical_color: string; protected_labels: string[];
};

/** Phase 3 (B14): DB-backed label-policy override, merged over static SSOT (fail-closed). */
export async function resolveEffectiveLabelPolicy(): Promise<typeof labelPolicy> {
  const { resolveLabelPolicy } = await import("../dynamic/config-registry.js");
  return resolveLabelPolicy(labelPolicy);
}
const human = Object.values(labelPolicy.human).flat();
const canonical = new Map(human.map((name) => [name.toLowerCase(), name]));
const patterns = labelPolicy.system_patterns.map((pattern) => new RegExp(pattern));

export function normalizeIssueLabels(labels: readonly string[]): string[] {
  const protectedIssue = labels.some((name) => typeof name === "string" && labelPolicy.protected_labels.includes(name.trim().toLowerCase()));
  const seen = new Set<string>();
  const result: string[] = [];
  for (const label of labels) {
    if (typeof label !== "string") throw new Error("Label names must be strings");
    const clean = label.trim();
    const name = protectedIssue ? clean : (Object.hasOwn(labelPolicy.aliases, clean.toLowerCase()) ? labelPolicy.aliases[clean.toLowerCase()] : undefined)
      ?? canonical.get(clean.toLowerCase()) ?? clean;
    if (name && !seen.has(name.toLowerCase())) {
      result.push(name); seen.add(name.toLowerCase());
    }
  }
  return result;
}

export function validateNewIssueLabels(labels: readonly string[], existing: ReadonlySet<string>, policy = labelPolicy): string[] {
  const normalized = normalizeIssueLabels(labels);
  const known = new Set([...existing].map((name) => name.toLowerCase()));
  const humanPool = Object.values(policy.human).flat();
  const polPatterns = policy.system_patterns.map((pattern) => new RegExp(pattern));
  const rejected = normalized.filter((name) => !known.has(name.toLowerCase()) && !humanPool.includes(name)
    && !policy.system_exact.includes(name) && !polPatterns.some((pattern) => pattern.test(name)));
  if (rejected.length) throw new Error(`Unapproved new label definitions: ${rejected.join(", ")}`);
  const types = normalized.filter((name) => policy.human.type.includes(name));
  if (types.length > 1) throw new Error(`Conflicting canonical human types: ${types.sort().join(", ")}`);
  return normalized;
}

type Request = (url: string, opts?: HttpOptions) => Promise<HttpResponse<unknown>>;
const scopedBase = /^https:\/\/api\.github\.com\/repos\/Supremeai-bd\/(supremeai|supremeai-public)$/i;

export async function prepareIssueLabels(
  labels: readonly string[], baseUrl: string, headers: Record<string, string>, request: Request = httpRequest,
): Promise<string[]> {
  // বাংলা: অন্য organisation/repo-র existing adapter contract বদল নয়।
  if (!scopedBase.test(baseUrl) || !labels.length) return [...labels];
  const readNames = async (): Promise<Set<string>> => {
    const names = new Set<string>();
    for (let page = 1; page <= 50; page++) {
      const response = await request(`${baseUrl}/labels?per_page=100&page=${page}`, { headers });
      if (!response.ok || !Array.isArray(response.data)) throw new Error("Complete label inventory unavailable");
      for (const label of response.data) {
        if (!label || typeof label !== "object" || typeof label.name !== "string" || !label.name) {
          throw new Error("Malformed GitHub label definition");
        }
        names.add(label.name.toLowerCase());
      }
      if (response.data.length < 100) return names;
    }
    throw new Error("GitHub label inventory pagination cap reached");
  };
  const existing = await readNames();
  // Phase 3 (B14): DB-backed label-policy override; DB down → static SSOT (fail-closed)
  const effective = await resolveEffectiveLabelPolicy();
  // বাংলা: শেষ label invalid হলেও প্রথম label তৈরি নয়; সব admission আগে।
  const normalized = validateNewIssueLabels(labels, existing, effective);
  for (const name of normalized) {
    if (existing.has(name.toLowerCase())) continue;
    const response = await request(`${baseUrl}/labels`, {
      method: "POST", headers, body: { name, color: effective.canonical_color },
    });
    if (!response.ok) {
      // বাংলা: সব 422 race নয়; readback-এ name না থাকলে validation failure।
      if (response.status !== 422 || !(await readNames()).has(name.toLowerCase())) {
        throw new Error(`GitHub label definition creation failed (HTTP ${response.status})`);
      }
    }
    existing.add(name.toLowerCase());
  }
  return normalized;
}
