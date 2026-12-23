/**
 * বাংলা মন্তব্য: অটোনোমাস এজেন্টের নতুন ফ্রন্টিয়ার টুলসমূহের একক উৎস (Single Source of Logic)।
 * Cloudflare Pages Edge (`functions/api/agent/execute.ts`) এবং Node Studio (`src/server/routes/agentExecute.ts`)
 * উভয় রানটাইম হুবহু এই একই ইমপ্লিমেন্টেশন ব্যবহার করে — কোনো কোড ডুপ্লিকেশন নেই।
 */

import { isProtectedWorkspaceFile, parseMcpSseOrJson, type McpJsonRpcEnvelope } from './edgeRuntime';
import { isAllowedMcpPort, MCP_ALLOWED_PORTS } from './mcpHostPolicy';
import { wrapUntrustedWebContent } from './agentToolContracts';
import { makeCapabilityReceipt } from './agentCapabilityReceipts';
import type { AgentToolAction } from './sharedTypes';
import type { AgentCapabilityReceipt, AgentExecutionStep } from './sharedTypes';

/**
 * বাংলা মন্তব্য (#2165): এজ-এক্সিকিউশনের রসিদ। ক্লায়েন্ট অ্যাকশন তৈরি হলে রসিদ রুটে
 * অ্যাকশনের জন্য তৈরি হয় (executor: 'client') — তাই শুধু অ্যাকশনহীন ফলাফল এখানে লেখা হয়।
 * `receipts` ঐচ্ছিক, যাতে পুরনো কলার (অন্য রানটাইম) ভাঙে না।
 */
function recordEdgeReceipt(
  receipts: AgentCapabilityReceipt[] | undefined,
  capability: string,
  status: 'completed' | 'failed' | 'blocked',
  detail?: string
): void {
  receipts?.push(makeCapabilityReceipt(capability, status, { executor: 'edge', detail }));
}

export interface VirtualWorkspaceBufferFile {
  path: string;
  lang?: string;
  content: string;
}

function normalizePosixRelPath(raw: string): string {
  return String(raw || '')
    .replace(/\\/g, '/')
    .replace(/^\/+/, '')
    .trim();
}

function escapeXml(str: string): string {
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;');
}

function encodeUtf8Base64(input: string): string {
  if (typeof Buffer !== 'undefined') {
    return Buffer.from(input, 'utf8').toString('base64');
  }
  const bytes = new TextEncoder().encode(input);
  let bin = '';
  for (let i = 0; i < bytes.length; i++) {
    bin += String.fromCharCode(bytes[i]);
  }
  return btoa(bin);
}

/**
 * 1. `search_workspace` — Cursor/Claude Code মানের ফাস্ট কোড সার্চ (লাইন নম্বরসহ)।
 */
export function executeSearchWorkspaceTool(params: {
  virtualFiles: VirtualWorkspaceBufferFile[];
  args: Record<string, unknown>;
  stepId: string;
  startedAt: number;
  steps: AgentExecutionStep[];
  receipts?: AgentCapabilityReceipt[];
}): Record<string, unknown> {
  const { virtualFiles, args, stepId, startedAt, steps, receipts } = params;
  const query = typeof args.query === 'string' ? args.query.trim() : '';
  const pathPrefix =
    typeof args.pathPrefix === 'string' ? normalizePosixRelPath(args.pathPrefix) : '';

  if (!query) {
    steps.push({
      id: stepId,
      label: 'Workspace search skipped (empty query)',
      tool: 'workspace_search',
      status: 'error',
      durationMs: Math.max(1, Date.now() - startedAt),
    });
    recordEdgeReceipt(receipts, 'search_workspace', 'blocked', 'query is required.');
    return { error: 'query is required.' };
  }

  const lowerQuery = query.toLowerCase();
  const matches: Array<{ path: string; line: number; snippet: string }> = [];

  for (const file of virtualFiles) {
    const normPath = normalizePosixRelPath(file.path);
    if (!normPath || isProtectedWorkspaceFile(normPath)) continue;
    if (pathPrefix && !normPath.startsWith(pathPrefix)) continue;

    const lines = file.content.split(/\r?\n/);
    for (let idx = 0; idx < lines.length; idx++) {
      if (lines[idx].toLowerCase().includes(lowerQuery)) {
        matches.push({
          path: normPath,
          line: idx + 1,
          snippet: lines[idx].trim().slice(0, 180),
        });
        if (matches.length >= 25) break;
      }
    }
    if (matches.length >= 25) break;
  }

  steps.push({
    id: stepId,
    label: `Searched workspace for "${query.slice(0, 32)}"`,
    tool: 'workspace_search',
    status: 'done',
    detail: `${matches.length} match(es)`,
    durationMs: Math.max(1, Date.now() - startedAt),
  });

  recordEdgeReceipt(receipts, 'search_workspace', 'completed', `${matches.length} match(es)`);
  return { query, matchCount: matches.length, matches };
}

/**
 * 2. `edit_workspace_file` — পুরো ফাইল রি-জেনারেট না করে সার্জিকাল search-and-replace প্যাচ।
 */
export function executeEditWorkspaceFileTool(params: {
  virtualFiles: VirtualWorkspaceBufferFile[];
  actions: AgentToolAction[];
  args: Record<string, unknown>;
  stepId: string;
  startedAt: number;
  steps: AgentExecutionStep[];
  receipts?: AgentCapabilityReceipt[];
}): Record<string, unknown> {
  const { virtualFiles, actions, args, stepId, startedAt, steps, receipts } = params;
  const targetPath = normalizePosixRelPath(String(args.path || ''));
  const oldText = typeof args.oldText === 'string' ? args.oldText : '';
  const newText = typeof args.newText === 'string' ? args.newText : '';

  if (!targetPath || isProtectedWorkspaceFile(targetPath)) {
    const err = !targetPath
      ? 'path is required.'
      : 'Editing protected environment or credential files is denied.';
    steps.push({
      id: stepId,
      label: `Edit blocked: ${targetPath || 'unknown'}`,
      tool: 'workspace_edit',
      status: 'error',
      detail: err,
      durationMs: Math.max(1, Date.now() - startedAt),
    });
    recordEdgeReceipt(receipts, 'edit_workspace_file', 'blocked', err);
    return { error: err };
  }

  if (!oldText) {
    recordEdgeReceipt(receipts, 'edit_workspace_file', 'blocked', 'oldText must be non-empty for surgical replacement.');
    return { error: 'oldText must be non-empty for surgical replacement.' };
  }

  const fileIdx = virtualFiles.findIndex(
    (f) => normalizePosixRelPath(f.path).toLowerCase() === targetPath.toLowerCase()
  );
  if (fileIdx < 0) {
    steps.push({
      id: stepId,
      label: `Edit target missing: ${targetPath}`,
      tool: 'workspace_edit',
      status: 'error',
      durationMs: Math.max(1, Date.now() - startedAt),
    });
    recordEdgeReceipt(receipts, 'edit_workspace_file', 'failed', `File "${targetPath}" is not in active workspace buffer.`);
    return { error: `File "${targetPath}" is not in active workspace buffer.` };
  }

  const current = virtualFiles[fileIdx];
  const matchPos = current.content.indexOf(oldText);
  if (matchPos < 0) {
    steps.push({
      id: stepId,
      label: `Patch mismatch in ${current.path}`,
      tool: 'workspace_edit',
      status: 'error',
      detail: 'oldText not found',
      durationMs: Math.max(1, Date.now() - startedAt),
    });
    recordEdgeReceipt(receipts, 'edit_workspace_file', 'failed', `oldText was not found in "${current.path}".`);
    return {
      error: `oldText was not found in "${current.path}". Call read_workspace_file first to copy exact lines.`,
    };
  }

  const updatedContent =
    current.content.slice(0, matchPos) +
    newText +
    current.content.slice(matchPos + oldText.length);
  virtualFiles[fileIdx] = {
    ...current,
    content: updatedContent,
  };

  const normalizedAll = virtualFiles.map((f) => ({
    path: f.path,
    lang: f.lang || 'text',
    content: f.content,
  }));

  actions.push({
    id: `act_edit_${actions.length + 1}`,
    type: 'update_project',
    label: `Patched ${current.path}`,
    requiresApproval: false,
    payload: {
      title: 'Patched Workspace Project',
      entryFile: current.path,
      files: normalizedAll,
    },
  });

  // বাংলা (#2165): এজ বাফার প্যাচ হয়েছে, কিন্তু আসল প্রজেক্ট ক্লায়েন্টই আপডেট করবে — তাই `queued`।
  steps.push({
    id: stepId,
    label: `Patched ${current.path}`,
    tool: 'workspace_edit',
    status: 'queued',
    detail: `-${oldText.length} / +${newText.length} chars · queued for client apply`,
    durationMs: Math.max(1, Date.now() - startedAt),
  });

  return {
    queued: true,
    path: current.path,
    updatedLength: updatedContent.length,
  };
}

/**
 * 3. `generate_image` — শূন্য সার্ভার খরচে ($0) ভেক্টর ইলাস্ট্রেশন/পোস্টার কার্ড তৈরি।
 */
export function buildDeterministicIllustrationSvg(
  prompt: string,
  aspectRatio: '1:1' | '16:9' | '9:16'
): string {
  const dims =
    aspectRatio === '16:9'
      ? { w: 960, h: 540 }
      : aspectRatio === '9:16'
        ? { w: 540, h: 960 }
        : { w: 768, h: 768 };

  let hash = 2166136261;
  for (let i = 0; i < prompt.length; i++) {
    hash ^= prompt.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  const hueA = Math.abs(hash) % 360;
  const hueB = (hueA + 58) % 360;
  const hueC = (hueA + 145) % 360;

  const words = prompt.trim().split(/\s+/).slice(0, 14);
  const line1 = escapeXml(words.slice(0, 7).join(' '));
  const line2 = escapeXml(words.slice(7, 14).join(' '));

  const cx1 = Math.round(dims.w * (0.28 + ((Math.abs(hash >> 4) % 35) / 100)));
  const cy1 = Math.round(dims.h * 0.38);
  const cx2 = Math.round(dims.w * (0.68 - ((Math.abs(hash >> 8) % 28) / 100)));
  const cy2 = Math.round(dims.h * 0.56);

  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${dims.w} ${dims.h}" width="${dims.w}" height="${dims.h}">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="hsl(${hueA}, 68%, 14%)" />
      <stop offset="55%" stop-color="hsl(${hueB}, 62%, 20%)" />
      <stop offset="100%" stop-color="hsl(${hueC}, 70%, 12%)" />
    </linearGradient>
    <radialGradient id="orbA" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="hsl(${hueB}, 92%, 64%)" stop-opacity="0.55" />
      <stop offset="100%" stop-color="hsl(${hueB}, 92%, 64%)" stop-opacity="0" />
    </radialGradient>
    <radialGradient id="orbB" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="hsl(${hueC}, 90%, 62%)" stop-opacity="0.48" />
      <stop offset="100%" stop-color="hsl(${hueC}, 90%, 62%)" stop-opacity="0" />
    </radialGradient>
  </defs>
  <rect width="${dims.w}" height="${dims.h}" fill="url(#bg)" rx="24" />
  <circle cx="${cx1}" cy="${cy1}" r="${Math.round(Math.min(dims.w, dims.h) * 0.36)}" fill="url(#orbA)" />
  <circle cx="${cx2}" cy="${cy2}" r="${Math.round(Math.min(dims.w, dims.h) * 0.32)}" fill="url(#orbB)" />
  <g stroke="rgba(255,255,255,0.14)" stroke-width="1.5" fill="none">
    <circle cx="${Math.round(dims.w / 2)}" cy="${Math.round(dims.h * 0.44)}" r="${Math.round(Math.min(dims.w, dims.h) * 0.22)}" />
    <polygon points="${Math.round(dims.w / 2)},${Math.round(dims.h * 0.22)} ${Math.round(dims.w * 0.7)},${Math.round(dims.h * 0.58)} ${Math.round(dims.w * 0.3)},${Math.round(dims.h * 0.58)}" stroke="hsl(${hueB}, 95%, 72%)" stroke-opacity="0.55" />
  </g>
  <rect x="32" y="${dims.h - 128}" width="${dims.w - 64}" height="96" rx="16" fill="rgba(7, 11, 18, 0.72)" stroke="rgba(255,255,255,0.16)" />
  <text x="54" y="${dims.h - 86}" fill="#38bdf8" font-family="system-ui, -apple-system, sans-serif" font-size="13" font-weight="700" letter-spacing="1.2">SUPREMEAI VISUAL STUDIO</text>
  <text x="54" y="${dims.h - 60}" fill="#f8fafc" font-family="system-ui, -apple-system, sans-serif" font-size="17" font-weight="600">${line1}</text>
  ${line2 ? `<text x="54" y="${dims.h - 38}" fill="#cbd5e1" font-family="system-ui, -apple-system, sans-serif" font-size="15">${line2}</text>` : ''}
</svg>`;
}

export type ImageToolParams = {
  actions: AgentToolAction[];
  args: Record<string, unknown>;
  stepId: string;
  startedAt: number;
  steps: AgentExecutionStep[];
  receipts?: AgentCapabilityReceipt[];
};

export function executeGenerateImageTool(params: ImageToolParams): Record<string, unknown> {
  const { actions, args, stepId, startedAt, steps, receipts } = params;
  const prompt = String(args.prompt || '').trim().slice(0, 400);
  if (!prompt) {
    recordEdgeReceipt(receipts, 'generate_image', 'blocked', 'prompt is required for image generation.');
    return { error: 'prompt is required for image generation.' };
  }
  const rawRatio = String(args.aspectRatio || '1:1').trim();
  const aspectRatio: '1:1' | '16:9' | '9:16' =
    rawRatio === '16:9' || rawRatio === '9:16' ? rawRatio : '1:1';

  const svg = buildDeterministicIllustrationSvg(prompt, aspectRatio);
  const dataUrl = `data:image/svg+xml;base64,${encodeUtf8Base64(svg)}`;

  actions.push({
    id: `act_img_${actions.length + 1}`,
    type: 'generate_image',
    label: `Generated visual (${aspectRatio}): ${prompt.slice(0, 48)}`,
    requiresApproval: false,
    payload: {
      prompt,
      dataUrl,
      mimeType: 'image/svg+xml',
      aspectRatio,
    },
  });

  // বাংলা (#2165): অ্যাসেট এজে তৈরি, কিন্তু ক্লায়েন্টে দেখানো এখনো বাকি — তাই `queued`।
  steps.push({
    id: stepId,
    label: `Generated visual (${aspectRatio})`,
    tool: 'generate_image',
    status: 'queued',
    detail: `${prompt.slice(0, 64)} · queued for display in the client`,
    durationMs: Math.max(1, Date.now() - startedAt),
  });

  return {
    generated: true,
    aspectRatio,
    mimeType: 'image/svg+xml',
    note: 'Visual asset attached to assistant response.',
  };
}

/**
 * 4. `save_user_memory` — দীর্ঘমেয়াদী ক্রস-সেশন ইউজার প্রেফারেন্স ও ফ্যাক্ট সংরক্ষণ।
 */
export function executeSaveUserMemoryTool(params: {
  actions: AgentToolAction[];
  args: Record<string, unknown>;
  stepId: string;
  startedAt: number;
  steps: AgentExecutionStep[];
  receipts?: AgentCapabilityReceipt[];
}): Record<string, unknown> {
  const { actions, args, stepId, startedAt, steps, receipts } = params;
  const content = String(args.content || '').trim().slice(0, 500);
  if (!content) {
    recordEdgeReceipt(receipts, 'save_user_memory', 'blocked', 'content is required to save memory.');
    return { error: 'content is required to save memory.' };
  }
  const rawKind = String(args.kind || 'fact').toLowerCase();
  const kind: 'fact' | 'preference' | 'decision' | 'task' =
    rawKind === 'preference' || rawKind === 'decision' || rawKind === 'task' ? rawKind : 'fact';

  actions.push({
    id: `act_mem_${actions.length + 1}`,
    type: 'save_memory',
    label: `Remember (${kind}): ${content.slice(0, 56)}`,
    requiresApproval: false,
    payload: { content, kind },
  });

  // বাংলা (#2165): এজ কিছু সংরক্ষণ করেনি — ক্লায়েন্টই মেমোরি-সিঙ্ক করবে; তাই `queued`, `Saved` নয়।
  steps.push({
    id: stepId,
    label: `Queued ${kind} for AI Memory`,
    tool: 'save_memory',
    status: 'queued',
    detail: `${content.slice(0, 64)} · queued for memory sync`,
    durationMs: Math.max(1, Date.now() - startedAt),
  });

  return { queuedForMemorySync: true, kind, content };
}

/**
 * 5. `invoke_mcp_tool` — SSRF-সুরক্ষিত Personal MCP Gateway / বাহ্যিক MCP সার্ভার ব্রিজ।
 * রিড-ওনলি কল সরাসরি চলে; রাইট/বাহ্যিক অ্যাকশনের জন্য `TaskApprovalCard` HITL অনুমোদন চায়।
 */
export async function executeInvokeMcpTool(params: {
  actions: AgentToolAction[];
  args: Record<string, unknown>;
  stepId: string;
  startedAt: number;
  steps: AgentExecutionStep[];
  receipts?: AgentCapabilityReceipt[];
  isApproved?: (actionId: string) => boolean;
  isRestrictedHost: (hostname: string) => boolean;
  isTrustedHost: (hostname: string, extraHosts?: readonly string[]) => boolean;
  extraTrustedHosts?: readonly string[];
  safeJsonRpcFetch: (url: string, bodyJson: string) => Promise<{ ok: boolean; status: number; text: string }>;
}): Promise<Record<string, unknown>> {
  const { actions, args, stepId, startedAt, steps, receipts, isApproved, isRestrictedHost, isTrustedHost, extraTrustedHosts, safeJsonRpcFetch } = params;
  const rawUrl = String(args.serverUrl || '').trim();
  const toolName = String(args.toolName || '').trim().slice(0, 100);
  const argumentsJson =
    typeof args.argumentsJson === 'string' && args.argumentsJson.trim()
      ? args.argumentsJson.trim().slice(0, 4000)
      : '{}';
  const readOnly = args.readOnly === true;

  if (!rawUrl || !toolName) {
    recordEdgeReceipt(receipts, 'invoke_mcp_tool', 'blocked', 'serverUrl and toolName are required.');
    return { error: 'serverUrl and toolName are required.' };
  }

  let parsedUrl: URL;
  try {
    parsedUrl = new URL(rawUrl);
    if (parsedUrl.protocol !== 'https:' || isRestrictedHost(parsedUrl.hostname)) {
      throw new Error('MCP serverUrl must be a public https:// endpoint.');
    }
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : 'Invalid MCP serverUrl.';
    steps.push({
      id: stepId,
      label: `Blocked MCP endpoint: ${rawUrl.slice(0, 40)}`,
      tool: 'invoke_mcp',
      status: 'error',
      detail: msg,
      durationMs: Math.max(1, Date.now() - startedAt),
    });
    recordEdgeReceipt(receipts, 'invoke_mcp_tool', 'blocked', msg);
    return { error: msg };
  }

  // বাংলা মন্তব্য: #2162 — সার্ভার-সাইড ট্রাস্টেড MCP হোস্ট allowlist বাধ্যতামূলক।
  // রেজিস্টার্ড নয় এমন হোস্ট (Personal Gateway / SUPREMEAI_TRUSTED_MCP_HOSTS বাদে)
  // read-only ডাইরেক্ট কল ও approval-স্টেজিং — দুই পথেই reject হবে (fail-closed)।
  if (!isTrustedHost(parsedUrl.hostname, extraTrustedHosts)) {
    const msg =
      `MCP host '${parsedUrl.hostname}' is not registered/trusted. Allowed: *.mcp.supremeai.ai ` +
      'or hosts in SUPREMEAI_TRUSTED_MCP_HOSTS.';
    steps.push({
      id: stepId,
      label: `Unregistered MCP host: ${parsedUrl.hostname}`,
      tool: 'invoke_mcp',
      status: 'error',
      detail: 'Blocked by trusted-host allowlist (issue #2162).',
      durationMs: Math.max(1, Date.now() - startedAt),
    });
    recordEdgeReceipt(receipts, 'invoke_mcp_tool', 'blocked', msg);
    return { error: msg };
  }

  // #2700 N3 (P1): contract port policy — trusted host হলেও অনুমোদিত পোর্ট
  // (allowedPorts) ছাড়া কল বাতিল (Python mcp_security.py-এর parity)।
  if (!isAllowedMcpPort(parsedUrl)) {
    const msg = `MCP port ${parsedUrl.port} is not allowed. Allowed ports: ${MCP_ALLOWED_PORTS.join(', ')}.`;
    steps.push({
      id: stepId,
      label: `Blocked MCP endpoint port: ${parsedUrl.port}`,
      tool: 'invoke_mcp',
      status: 'error',
      detail: 'Blocked by network-policy allowedPorts (issue #2700 N3).',
      durationMs: Math.max(1, Date.now() - startedAt),
    });
    recordEdgeReceipt(receipts, 'invoke_mcp_tool', 'blocked', msg);
    return { error: msg };
  }

  let parsedArgs: Record<string, unknown> = {};
  try {
    const candidate = JSON.parse(argumentsJson);
    if (candidate && typeof candidate === 'object' && !Array.isArray(candidate)) {
      parsedArgs = candidate as Record<string, unknown>;
    }
  } catch {
    recordEdgeReceipt(receipts, 'invoke_mcp_tool', 'blocked', 'argumentsJson must be a valid JSON object string.');
    return { error: 'argumentsJson must be a valid JSON object string.' };
  }

  if (!readOnly) {
    const mcpAction: AgentToolAction = {
      id: `act_mcp_${actions.length + 1}`,
      type: 'invoke_mcp',
      label: `Invoke MCP tool "${toolName}" on ${parsedUrl.hostname}`,
      requiresApproval: true,
      payload: {
        serverUrl: parsedUrl.toString(),
        toolName,
        argumentsJson: JSON.stringify(parsedArgs),
      },
    };
    actions.push(mcpAction);
    // বাংলা (#2165): রাইট-কল এজে চলে না — অনুমোদনের পর ক্লায়েন্ট চালাবে; তাই `queued`।
    const approved = isApproved?.(mcpAction.id) === true;
    steps.push({
      id: stepId,
      label: `Staged MCP tool "${toolName}" for approval`,
      tool: 'invoke_mcp',
      status: 'queued',
      detail: approved
        ? `${parsedUrl.hostname} · approved · handed to the client`
        : `${parsedUrl.hostname} · awaiting approval`,
      durationMs: Math.max(1, Date.now() - startedAt),
    });
    return approved
      ? { queued: true, serverUrl: parsedUrl.toString(), toolName }
      : {
          stagedForApproval: true,
          serverUrl: parsedUrl.toString(),
          toolName,
        };
  }

  const rpcBody = JSON.stringify({
    jsonrpc: '2.0',
    id: `mcp_${Date.now()}`,
    method: 'tools/call',
    params: {
      name: toolName,
      arguments: parsedArgs,
    },
  });

  try {
    const res = await safeJsonRpcFetch(parsedUrl.toString(), rpcBody);
    // #2700 N2 (P0): HTTP 200 ≠ tool success — চারটি আলাদা যাচাই:
    // (1) HTTP status, (2) JSON-RPC envelope validity, (3) JSON-RPC error,
    // (4) MCP result.isError। শুধু সব পাস হলে step `done` + receipt `completed`।
    const httpDetail = `HTTP ${res.status} · ${parsedUrl.hostname}`;
    const wrappedBody = wrapUntrustedWebContent(res.text.slice(0, 4000), parsedUrl.toString());
    const failStepAndReceipt = (detail: string, receiptDetail: string) => {
      steps.push({
        id: stepId,
        label: `Called MCP tool "${toolName}"`,
        tool: 'invoke_mcp',
        status: 'error',
        detail,
        durationMs: Math.max(1, Date.now() - startedAt),
      });
      recordEdgeReceipt(receipts, 'invoke_mcp_tool', 'failed', receiptDetail);
    };

    // (1) HTTP status
    if (!res.ok) {
      failStepAndReceipt(httpDetail, `${httpDetail} — HTTP status not OK`);
      return { ok: false, statusCode: res.status, result: wrappedBody };
    }

    // (2) JSON-RPC envelope validity (SSE বা plain JSON; parse fail = invalid)
    let envelope: McpJsonRpcEnvelope | null = null;
    try {
      envelope = parseMcpSseOrJson(res.text);
    } catch {
      envelope = null;
    }
    const validEnvelope =
      envelope !== null &&
      typeof envelope === 'object' &&
      !Array.isArray(envelope) &&
      ('result' in envelope || 'error' in envelope);
    if (!validEnvelope || envelope === null) {
      failStepAndReceipt(
        `${httpDetail} · response body is not a valid JSON-RPC envelope`,
        `${httpDetail} — HTTP 200 but body is not a valid JSON-RPC envelope`
      );
      return { ok: false, statusCode: res.status, result: wrappedBody };
    }

    // (3) JSON-RPC error
    if (envelope.error) {
      const rpcMsg =
        typeof envelope.error === 'object' && envelope.error
          ? envelope.error.message || JSON.stringify(envelope.error)
          : String(envelope.error);
      failStepAndReceipt(
        `${httpDetail} · JSON-RPC error: ${rpcMsg.slice(0, 200)}`,
        `${httpDetail} — JSON-RPC error: ${rpcMsg.slice(0, 200)}`
      );
      return { ok: false, statusCode: res.status, jsonRpcError: rpcMsg, result: wrappedBody };
    }

    // (4) MCP tool-level isError
    const rpcResult = envelope.result as { isError?: boolean } | undefined;
    if (rpcResult && rpcResult.isError === true) {
      failStepAndReceipt(
        `${httpDetail} · MCP tool reported isError=true`,
        `${httpDetail} — MCP tool reported isError=true`
      );
      return { ok: false, statusCode: res.status, toolError: true, result: wrappedBody };
    }

    steps.push({
      id: stepId,
      label: `Called MCP tool "${toolName}"`,
      tool: 'invoke_mcp',
      status: 'done',
      detail: `${httpDetail} · jsonrpc ok`,
      durationMs: Math.max(1, Date.now() - startedAt),
    });
    recordEdgeReceipt(receipts, 'invoke_mcp_tool', 'completed', `${httpDetail} · jsonrpc ok`);
    return {
      ok: true,
      statusCode: res.status,
      result: wrappedBody,
    };
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : 'MCP tool call failed';
    steps.push({
      id: stepId,
      label: `MCP call failed: ${toolName}`,
      tool: 'invoke_mcp',
      status: 'error',
      detail: msg,
      durationMs: Math.max(1, Date.now() - startedAt),
    });
    recordEdgeReceipt(receipts, 'invoke_mcp_tool', 'failed', msg);
    return { error: msg };
  }
}
