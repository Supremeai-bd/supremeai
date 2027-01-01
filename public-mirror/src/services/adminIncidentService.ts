import { apiClient, ApiError } from './apiClient';
import { secureRandomToken } from '../utils/secureRandom';
import { applyIncidentPatch } from '../shared/incidentLifecycle';
import type {
  AdminIncident,
  CreateIncidentInput,
  UpdateIncidentInput,
} from '../types/incidents';
import { safeStorage } from '../utils/safeStorage';

const LOCAL_INCIDENTS_KEY = 'supremeai_admin_incidents_v1';

export interface IncidentsLoadResult {
  incidents: AdminIncident[];
  source: 'live' | 'local';
  lastUpdatedMs: number;
}

export interface IncidentMutationResult {
  incident: AdminIncident;
  source: 'live' | 'local';
}

const INCIDENT_STATUS_ALIASES: Record<string, AdminIncident['status']> = {
  active: 'open',
  new: 'open',
  pending: 'open',
  investigating: 'acknowledged',
  monitoring: 'mitigated',
  contained: 'mitigated',
  closed: 'resolved',
  done: 'resolved',
  completed: 'resolved',
};

const INCIDENT_SEVERITY_ALIASES: Record<string, AdminIncident['severity']> = {
  // বাংলা মন্তব্য (#3240): sentinel/system_incidents writer-এর severity শব্দভাণ্ডার
  // ('critical' | 'warning') frontend enum-এর সাথে মেলে না — boundary-তে normalize।
  warning: 'high',
  error: 'critical',
  info: 'low',
  moderate: 'medium',
};

// বাংলা মন্তব্য (#3240): live/local যেকোনো উৎসের incident-ই একই normalization পায় —
// অজানা status → 'open' (unresolved default), অজানা severity → alias বা 'medium'।
// ফলে total pill, lifecycle counts ও severity chart একই গণনা দেখায়।
export function normalizeAdminIncident(raw: AdminIncident): AdminIncident {
  const rawStatus = typeof raw.status === 'string' ? raw.status.toLowerCase() : '';
  const status =
    rawStatus === 'open' ||
    rawStatus === 'acknowledged' ||
    rawStatus === 'mitigated' ||
    rawStatus === 'resolved'
      ? rawStatus
      : (INCIDENT_STATUS_ALIASES[rawStatus] ?? 'open');
  const rawSeverity = typeof raw.severity === 'string' ? raw.severity.toLowerCase() : '';
  const severity =
    rawSeverity === 'critical' ||
    rawSeverity === 'high' ||
    rawSeverity === 'medium' ||
    rawSeverity === 'low'
      ? rawSeverity
      : (INCIDENT_SEVERITY_ALIASES[rawSeverity] ?? 'medium');
  return { ...raw, status, severity };
}

function readLocalIncidents(): AdminIncident[] {
  const parsed = safeStorage.getJson<unknown>(LOCAL_INCIDENTS_KEY, []);
  return Array.isArray(parsed) ? (parsed as AdminIncident[]).map(normalizeAdminIncident) : [];
}

function writeLocalIncidents(list: AdminIncident[]): void {
  safeStorage.setJson(LOCAL_INCIDENTS_KEY, list);
}

function isFallbackEligibleError(err: unknown): boolean {
  if (err instanceof ApiError) {
    return err.status === 404 || err.status === 501 || err.status === 502 || err.status === 503 || err.status === 0;
  }
  if (err instanceof TypeError) return true;
  return false;
}

// বাংলা মন্তব্য: দুর্বল Math.random() বাদ দিয়ে ক্রিপ্টো-নিরাপদ লোকাল আইডি জেনারেশন।
function localId(prefix: string): string {
  return `${prefix}_${secureRandomToken(8)}`;
}

export const adminIncidentService = {
  getCached(): AdminIncident[] {
    return readLocalIncidents();
  },

  async list(): Promise<IncidentsLoadResult> {
    try {
      const res = await apiClient.get<{ incidents?: AdminIncident[] }>('/api/admin/incidents');
      const incidents = Array.isArray(res.incidents)
        ? res.incidents.map(normalizeAdminIncident)
        : [];
      writeLocalIncidents(incidents);
      return { incidents, source: 'live', lastUpdatedMs: Date.now() };
    } catch (err) {
      if (!isFallbackEligibleError(err)) throw err;
      return {
        incidents: readLocalIncidents(),
        source: 'local',
        lastUpdatedMs: Date.now(),
      };
    }
  },

  async create(input: CreateIncidentInput, actor = 'admin'): Promise<IncidentMutationResult> {
    try {
      const res = await apiClient.post<{ incident: AdminIncident }>('/api/admin/incidents', input);
      return { incident: res.incident, source: 'live' };
    } catch (err) {
      if (!isFallbackEligibleError(err)) throw err;
      const now = new Date().toISOString();
      const incident: AdminIncident = {
        id: localId('inc'),
        title: input.title.trim(),
        description: (input.description || '').trim(),
        status: 'open',
        severity: input.severity,
        service: (input.service || 'platform').trim() || 'platform',
        assignee: input.assignee?.trim() || null,
        sourceAlertId: input.sourceAlertId ?? null,
        createdAt: now,
        updatedAt: now,
        acknowledgedAt: null,
        acknowledgedBy: null,
        mitigatedAt: null,
        mitigatedBy: null,
        resolvedAt: null,
        resolvedBy: null,
        resolutionNotes: null,
        timeline: [
          {
            id: localId('tl'),
            at: now,
            actor,
            action: 'created',
            toStatus: 'open',
            note: input.description?.trim() || undefined,
          },
        ],
      };
      const existing = readLocalIncidents();
      writeLocalIncidents([incident, ...existing]);
      return { incident, source: 'local' };
    }
  },

  async update(
    id: string,
    patch: UpdateIncidentInput,
    actor = 'admin'
  ): Promise<IncidentMutationResult> {
    try {
      const res = await apiClient.patch<{ incident: AdminIncident }>(
        `/api/admin/incidents/${encodeURIComponent(id)}`,
        patch
      );
      return { incident: res.incident, source: 'live' };
    } catch (err) {
      if (!isFallbackEligibleError(err)) throw err;
      const existing = readLocalIncidents();
      const idx = existing.findIndex((i) => i.id === id);
      if (idx === -1) throw new Error('Incident not found', { cause: err });
      const updated = applyIncidentPatch(existing[idx], patch, actor, () => localId('tl'));
      existing[idx] = updated;
      writeLocalIncidents(existing);
      return { incident: updated, source: 'local' };
    }
  },

  async remove(id: string): Promise<void> {
    try {
      await apiClient.delete(`/api/admin/incidents/${encodeURIComponent(id)}`);
    } catch (err) {
      if (!isFallbackEligibleError(err)) throw err;
      const filtered = readLocalIncidents().filter((i) => i.id !== id);
      writeLocalIncidents(filtered);
    }
  },
};
