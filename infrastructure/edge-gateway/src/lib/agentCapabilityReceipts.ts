/**
 * বাংলা মন্তব্য (#2165): সক্ষমতার রসিদ (capability receipt) তৈরি ও সমষ্টি — এজ রুট,
 * Core ও Gateway একই শব্দভাণ্ডার ব্যবহার করে। শব্দভাণ্ডারের SSOT হলো
 * `public-mirror/packages/contracts/agent-capability-receipts.json`; এই মডিউলের
 * কনস্ট্যান্ট ও নিয়ম `agentCapabilityReceipts.test.ts`-এ সেই JSON-এর সাথে মিলিয়ে দেখা হয়।
 *
 * কেন দরকার: আগে রুট ক্লায়েন্টের হাতে যাওয়া কাজকেও `done`/`completed` বলত — এখন
 * `queued` বলা হয়, আর `completed` কেবল এজে চলে যাচাই হওয়া কাজের জন্য থাকে।
 */
import type {
  AgentCapabilityExecutor,
  AgentCapabilityLifecycleStage,
  AgentCapabilityReceipt,
  AgentCapabilityStatus,
} from './sharedTypes';

export const AGENT_CAPABILITY_LIFECYCLE: readonly AgentCapabilityLifecycleStage[] = [
  'requested',
  'authorized',
  'executed',
  'verified',
  'completed',
];

export const AGENT_CAPABILITY_STATUSES: readonly AgentCapabilityStatus[] = [
  'queued',
  'needs_approval',
  'partial',
  'failed',
  'blocked',
  'completed',
];

/** একক রসিদে কখনো বসে না — শুধু সমষ্টিতে। */
export const AGENT_CAPABILITY_AGGREGATE_ONLY_STATUSES: readonly AgentCapabilityStatus[] = ['partial'];

export const AGENT_CAPABILITY_EXECUTORS: readonly AgentCapabilityExecutor[] = [
  'edge',
  'client',
  'gateway',
  'core',
];

export const AGENT_CAPABILITY_STAGE_BY_STATUS: Readonly<
  Record<Exclude<AgentCapabilityStatus, 'partial'>, { allowed: readonly AgentCapabilityLifecycleStage[]; default: AgentCapabilityLifecycleStage }>
> = {
  needs_approval: { allowed: ['requested'], default: 'requested' },
  blocked: { allowed: ['requested'], default: 'requested' },
  queued: { allowed: ['requested', 'authorized'], default: 'authorized' },
  failed: { allowed: ['executed'], default: 'executed' },
  completed: { allowed: ['completed'], default: 'completed' },
};

export const AGENT_CAPABILITY_AGGREGATION = {
  noReceipts: 'completed',
  firstMatch: 'needs_approval',
  uniform: ['completed', 'queued', 'failed', 'blocked'],
  mixed: 'partial',
} as const;

export interface MakeReceiptOptions {
  executor: AgentCapabilityExecutor;
  stage?: AgentCapabilityLifecycleStage;
  actionId?: string;
  detail?: string;
}

/**
 * একটি রসিদ তৈরি করে। ভুল status/stage জোড়া বা অজানা executor হলে exception — ভুল রসিদ
 * কখনো নীরবে তৈরি হয় না (fail-closed)।
 */
export function makeCapabilityReceipt(
  capability: string,
  status: Exclude<AgentCapabilityStatus, 'partial'>,
  options: MakeReceiptOptions
): AgentCapabilityReceipt {
  const name = String(capability || '').trim();
  if (!name) throw new Error('capability name is required for a receipt');
  if (!AGENT_CAPABILITY_EXECUTORS.includes(options.executor)) {
    throw new Error(`unknown capability executor: ${String(options.executor)}`);
  }
  const rule = AGENT_CAPABILITY_STAGE_BY_STATUS[status];
  if (!rule) throw new Error(`unknown capability status: ${String(status)}`);
  const stage = options.stage ?? rule.default;
  if (!rule.allowed.includes(stage)) {
    throw new Error(`stage "${stage}" is not allowed for status "${status}"`);
  }
  return {
    capability: name,
    executor: options.executor,
    stage,
    status,
    ...(options.actionId ? { actionId: options.actionId } : {}),
    ...(options.detail ? { detail: options.detail } : {}),
  };
}

/**
 * রসিদগুলোর সমষ্টি স্ট্যাটাস:
 * 1) কোনো রসিদ না থাকলে `completed` (কিছু অনুরোধই হয়নি, কিছু বাকিও নেই);
 * 2) একটিও `needs_approval` থাকলে `needs_approval`;
 * 3) সব রসিদ একই স্ট্যাটাসে হলে সেই স্ট্যাটাস;
 * 4) নাহলে `partial`।
 */
export function aggregateCapabilityStatus(
  receipts: readonly AgentCapabilityReceipt[]
): AgentCapabilityStatus {
  if (receipts.length === 0) return AGENT_CAPABILITY_AGGREGATION.noReceipts;
  if (receipts.some((r) => r.status === AGENT_CAPABILITY_AGGREGATION.firstMatch)) {
    return AGENT_CAPABILITY_AGGREGATION.firstMatch;
  }
  const first = receipts[0].status;
  return receipts.every((r) => r.status === first) ? first : AGENT_CAPABILITY_AGGREGATION.mixed;
}
