/**
 * বাংলা মন্তব্য (#2226 A4/A7): network-policy contract-এর edge-side parity test।
 *
 * `packages/contracts/network-policy.json` একটাই সত্য-সূত্র — এই টেস্ট নিশ্চিত করে
 * edge runtime (agentToolContracts/edgeRuntime/mcpHostPolicy) ঠিক contract-এর
 * মতোই enforce করে: trusted suffixes, restricted নাম/suffix, CORS origin/header
 * ম্যাট্রিক্স। Python পাশের সমতুল্য: `tests/test_network_policy_parity.py`।
 */
import { describe, expect, it } from 'vitest';
import networkPolicy from '../../../../public-mirror/packages/contracts/network-policy.json';
import { DEFAULT_TRUSTED_MCP_SUFFIXES } from './agentToolContracts';
import { evaluateMcpTargetTrust, isTrustedMcpHost, MCP_ALLOWED_PORTS } from './mcpHostPolicy';
import { applyCorsHeaders, isAllowedEdgeOrigin, isRestrictedEdgeHost } from './edgeRuntime';

describe('network-policy contract parity (#2226 A4/A7)', () => {
  it('trusted MCP suffixes come from the contract', () => {
    expect([...DEFAULT_TRUSTED_MCP_SUFFIXES]).toEqual(networkPolicy.trustedHost.defaultSuffixes);
    expect(isTrustedMcpHost('user.mcp.supremeai.ai')).toBe(true);
    expect(isTrustedMcpHost('evil-mcp.supremeai.ai.attacker.com')).toBe(false);
  });

  it('MCP allowed ports enforced exactly per contract (#2700 N3)', () => {
    expect([...MCP_ALLOWED_PORTS]).toEqual(networkPolicy.trustedHost.allowedPorts);
    // trusted host + standard port → গ্রহণযোগ্য
    expect(
      evaluateMcpTargetTrust('https://alice.mcp.supremeai.ai/mcp', { isRestrictedHost: isRestrictedEdgeHost })
        .trusted
    ).toBe(true);
    // trusted host + non-standard port → বাতিল (contract allowedPorts)
    const bad = evaluateMcpTargetTrust('https://alice.mcp.supremeai.ai:8443/mcp', {
      isRestrictedHost: isRestrictedEdgeHost,
    });
    expect(bad.trusted).toBe(false);
    expect(bad.reason).toContain('Allowed ports');
  });

  it('restricted host names/suffixes enforced exactly per contract', () => {
    for (const name of networkPolicy.trustedHost.restrictedNames) {
      expect(isRestrictedEdgeHost(name), name).toBe(true);
    }
    for (const suffix of networkPolicy.trustedHost.restrictedSuffixes) {
      expect(isRestrictedEdgeHost(`host${suffix}`), suffix).toBe(true);
    }
    expect(isRestrictedEdgeHost('example.com')).toBe(false);
  });

  it('CORS allowed origins enforced exactly per contract (union list)', () => {
    for (const origin of networkPolicy.cors.allowedOrigins) {
      expect(isAllowedEdgeOrigin(origin, 'https://edge.supremeai.bd'), origin).toBe(true);
    }
    expect(isAllowedEdgeOrigin('https://evil-attacker.example', 'https://edge.supremeai.bd')).toBe(
      false
    );
    for (const prefix of networkPolicy.cors.originPrefixes) {
      expect(isAllowedEdgeOrigin(`${prefix}//app`, 'https://edge.supremeai.bd'), prefix).toBe(true);
    }
  });

  it('CORS header matrix matches the contract byte-for-byte', () => {
    const headers = new Headers();
    applyCorsHeaders(headers, 'https://supremeai-studio.pages.dev', 'https://edge.supremeai.bd');
    expect(headers.get('Access-Control-Allow-Headers')).toBe(
      networkPolicy.cors.allowedHeaders.join(', ')
    );
    expect(headers.get('Access-Control-Expose-Headers')).toBe(
      networkPolicy.cors.exposedHeaders.join(', ')
    );
    expect(headers.get('Access-Control-Allow-Methods')).toBe(networkPolicy.cors.allowedMethods);
  });

  it('contract schema guard', () => {
    expect(networkPolicy.schemaVersion).toBe('1.0.0');
    expect(networkPolicy.cors.wsAllowedOrigins.length).toBeGreaterThan(0);
  });
});
