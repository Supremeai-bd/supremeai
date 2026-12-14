/**
 * বাংলা মন্তব্য (#2226 A9): edge-এর PII sanitizer contract parity test।
 *
 * `packages/contracts/pii-policy.json` একটাই সত্য-সূত্র — Python লেখক
 * (ssot_adapter/sidecar) ও edge userMemories একই patterns + testVectors ব্যবহার করে।
 * Python পাশ: `tests/test_pii_policy_parity.py`।
 */
import { describe, expect, it } from 'vitest';
import piiPolicy from '../../../../public-mirror/packages/contracts/pii-policy.json';
import { stripMemoryPii } from './userMemories';

describe('pii-policy contract parity (#2226 A9)', () => {
  it('contract testVectors hold for the edge sanitizer', () => {
    for (const vector of piiPolicy.testVectors) {
      expect(stripMemoryPii(vector.input), vector.input).toBe(vector.expected);
    }
  });

  it('patterns and applyOrder come from the contract', () => {
    expect(piiPolicy.applyOrder).toEqual(['email', 'phone', 'card']);
    expect(Object.keys(piiPolicy.patterns).sort()).toEqual(['card', 'email', 'phone']);
    // প্রতিটি pattern JS RegExp-এ compile হয় (Workers-compatible: lookbehind OK)
    for (const key of piiPolicy.applyOrder) {
      expect(() => new RegExp(piiPolicy.patterns[key as keyof typeof piiPolicy.patterns])).not.toThrow();
    }
  });

  it('redacts each PII class', () => {
    expect(stripMemoryPii('mail me at someone@example.com')).toContain('[EMAIL]');
    expect(stripMemoryPii('ring +1 (415) 555-2671 now')).toContain('[PHONE]');
    expect(stripMemoryPii('plain note with nothing to hide')).toBe(
      'plain note with nothing to hide'
    );
  });
});
