/**
 * বাংলা মন্তব্য: MCP টার্গেট হোস্ট-ট্রাস্ট পলিসি (issue #2162, Step-1.1)।
 *
 * WHY (issue #2162 acceptance ২):
 *   আগে `invoke_mcp_tool` শুধু https + restricted-host ব্লক করত — যেকোনো
 *   পাবলিক HTTPS হোস্ট গ্রহণযোগ্য ছিল। এখন সার্ভার-সাইডে নিবন্ধিত/বিশ্বস্ত
 *   হোস্ট allowlist বাধ্যতামূলক: ইউজারের Personal MCP Gateway
 *   (`*.mcp.supremeai.ai`) অথবা ডিপ্লয়মেন্ট-লেভেল allowlist
 *   (`SUPREMEAI_TRUSTED_MCP_HOSTS`)। এর বাইরের হোস্ট reject হবে।
 *
 * নিয়ম:
 *   - কনস্ট্যান্টগুলো `agentToolContracts.ts` (SSOT)-এ থাকে — উভয় রানটাইম
 *     একই নিয়ম ব্যবহার করে।
 *   - এই মডিউল ব্রাউজার/এজ দুই জায়গায় চলতে পারে (fetch ছাড়া pure logic)।
 */

import {
  DEFAULT_TRUSTED_MCP_SUFFIXES,
  MCP_HOST_ALLOWLIST_ENV,
} from './agentToolContracts';
// বাংলা (#2700 N3): allowed ports এখন কন্ট্রাক্ট SSOT থেকে — hardcode নয়।
import networkPolicy from '../../../../public-mirror/packages/contracts/network-policy.json';

export { DEFAULT_TRUSTED_MCP_SUFFIXES, MCP_HOST_ALLOWLIST_ENV };

/** #2700 N3: contract `trustedHost.allowedPorts` — Python `mcp_security.py`-এর সমতুল্য। */
export const MCP_ALLOWED_PORTS: readonly number[] = networkPolicy.trustedHost.allowedPorts;

/**
 * বাংলা (#2700 N3): explicit non-standard port নিষিদ্ধ (Python semantics:
 * `parsed.port is not None and parsed.port not in allowed_ports` → deny)।
 * URL API default port গুনে না (`https://host:443`.port === ''), তাই
 * default-port URL স্বয়ংক্রিভায় allow থাকে — Python `urlparse().port`-এর সাথে parity।
 */
export function isAllowedMcpPort(parsed: URL): boolean {
  if (parsed.port === '') return true;
  return MCP_ALLOWED_PORTS.includes(Number(parsed.port));
}

/** বাংলা মন্তব্য: env-এ কমা-বিভাজিত allowlist নিরাপদে parse করা (dedupe + lowercase + trailing-dot strip)। */
export function parseTrustedMcpHosts(raw: string | undefined | null): string[] {
  if (!raw) return [];
  const cleaned = raw
    .split(',')
    .map((entry) => entry.trim().toLowerCase().replace(/\.$/, ''))
    .filter((entry) => entry.length > 0 && /^[a-z0-9._*-]+$/.test(entry));
  return Array.from(new Set(cleaned));
}

/**
 * বাংলা মন্তব্য: হোস্টনেম ট্রাস্টেড কি না।
 * - ডিফল্ট ট্রাস্ট: সেই নিজের গেটওয়ে ডোমেইন + যেকোনো সাবডোমেইন।
 * - extraHosts: exact হোস্ট, leading-dot suffix (`.corp.example.com`) বা
 *   wildcard (`*.corp.example.com`) ফরম চলবে। suffix-আংশিক-ম্যাচ
 *   (`evil-mcp.supremeai.ai.attacker.com`) ধরা না পড়ার জন্য suffix ম্যাচ
 *   সবসময় ডট-সীমান্তে হয়।
 */
export function isTrustedMcpHost(hostname: string, extraHosts: readonly string[] = []): boolean {
  const host = String(hostname || '')
    .trim()
    .toLowerCase()
    .replace(/\.$/, '');
  if (!host) return false;
  for (const suffix of DEFAULT_TRUSTED_MCP_SUFFIXES) {
    const apex = suffix.slice(1);
    if (host === apex || host.endsWith(suffix)) return true;
  }
  for (const allowed of extraHosts) {
    if (allowed === host) return true;
    if (allowed.startsWith('*.') && (host.endsWith(allowed.slice(1)) || host === allowed.slice(2))) {
      return true;
    }
    if (allowed.startsWith('.') && host.endsWith(allowed)) return true;
  }
  return false;
}

export interface McpTargetTrustResult {
  trusted: boolean;
  hostname: string;
  reason: string;
}

/**
 * বাংলা মন্তব্য: এক URL-এর সম্পূর্ণ ট্রাস্ট মূল্যায়ন — protocol, restricted-host
 * ও allowlist একসাথে। `isRestrictedHost` রানটাইম-নিরপেক্ষ (edge/Studio) ইনজেক্ট করা হয়।
 */
export function evaluateMcpTargetTrust(
  serverUrl: string,
  options: {
    extraHosts?: readonly string[];
    isRestrictedHost?: (hostname: string) => boolean;
  } = {}
): McpTargetTrustResult {
  const { extraHosts = [], isRestrictedHost } = options;
  let parsed: URL;
  try {
    parsed = new URL(String(serverUrl || '').trim());
  } catch {
    return { trusted: false, hostname: '', reason: 'Invalid MCP serverUrl.' };
  }
  if (parsed.protocol !== 'https:') {
    return {
      trusted: false,
      hostname: parsed.hostname,
      reason: 'MCP serverUrl must use https://.',
    };
  }
  if (isRestrictedHost && isRestrictedHost(parsed.hostname)) {
    return {
      trusted: false,
      hostname: parsed.hostname,
      reason: 'Access to private network or metadata addresses is restricted.',
    };
  }
  if (!isTrustedMcpHost(parsed.hostname, extraHosts)) {
    return {
      trusted: false,
      hostname: parsed.hostname,
      reason: `MCP host '${parsed.hostname}' is not registered/trusted. Allowed: ${
        DEFAULT_TRUSTED_MCP_SUFFIXES.join(', ')
      } or ${MCP_HOST_ALLOWLIST_ENV}.`,
    };
  }
  // #2700 N3: contract port policy (SSOT) — trusted host হলেও অনুমোদিত পোর্ট ছাড়া বাতিল।
  if (!isAllowedMcpPort(parsed)) {
    return {
      trusted: false,
      hostname: parsed.hostname,
      reason: `MCP port ${parsed.port} is not allowed for '${parsed.hostname}'. Allowed ports: ${MCP_ALLOWED_PORTS.join(', ')}.`,
    };
  }
  return { trusted: true, hostname: parsed.hostname, reason: '' };
}
