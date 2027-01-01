import { describe, expect, it } from 'vitest';
import { normalizeAdminIncident } from './adminIncidentService';
import type { AdminIncident } from '../types/incidents';

// বাংলা মন্তব্য (#3240): sentinel-এর system_incidents row (severity 'warning',
// status ইত্যাদি writer-ভাষা) frontend enum-এর সাথে মেলে না। boundary
// normalization ছাড়া total-pill বনাম lifecycle/severity-chart গণনা ভিন্ন হতো।
function rawIncident(overrides: Record<string, unknown>): AdminIncident {
  return {
    id: 'inc-1',
    title: 'high_latency',
    description: '',
    status: 'open',
    severity: 'medium',
    service: 'gateway',
    assignee: null,
    sourceAlertId: null,
    createdAt: '2027-01-01T00:00:00Z',
    updatedAt: '2027-01-01T00:00:00Z',
    acknowledgedAt: null,
    acknowledgedBy: null,
    mitigatedAt: null,
    mitigatedBy: null,
    resolvedAt: null,
    resolvedBy: null,
    resolutionNotes: null,
    timeline: [],
    ...overrides,
  } as AdminIncident;
}

describe('normalizeAdminIncident (#3240)', () => {
  it('maps sentinel severity warning -> high', () => {
    const normalized = normalizeAdminIncident(
      rawIncident({ severity: 'warning' }),
    );
    expect(normalized.severity).toBe('high');
  });

  it('maps writer status aliases onto the frontend lifecycle enum', () => {
    expect(
      normalizeAdminIncident(rawIncident({ status: 'active' })).status,
    ).toBe('open');
    expect(
      normalizeAdminIncident(rawIncident({ status: 'investigating' })).status,
    ).toBe('acknowledged');
    expect(
      normalizeAdminIncident(rawIncident({ status: 'contained' })).status,
    ).toBe('mitigated');
    expect(
      normalizeAdminIncident(rawIncident({ status: 'closed' })).status,
    ).toBe('resolved');
  });

  it('passes through already-canonical values unchanged', () => {
    const normalized = normalizeAdminIncident(
      rawIncident({ status: 'mitigated', severity: 'critical' }),
    );
    expect(normalized.status).toBe('mitigated');
    expect(normalized.severity).toBe('critical');
  });

  it('defaults unknown status to open and unknown severity to medium', () => {
    const normalized = normalizeAdminIncident(
      rawIncident({ status: 'unresolved', severity: 'notice' }),
    );
    expect(normalized.status).toBe('open');
    expect(normalized.severity).toBe('medium');
  });

  it('preserves the remaining incident fields', () => {
    const normalized = normalizeAdminIncident(
      rawIncident({ severity: 'error', title: 'kept' }),
    );
    expect(normalized.severity).toBe('critical');
    expect(normalized.title).toBe('kept');
    expect(normalized.id).toBe('inc-1');
  });
});
